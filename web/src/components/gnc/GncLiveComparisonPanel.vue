<script setup lang="ts">
/**
 * Stage 3 — GNC Live Comparison Lab — slice 1.B (MVP panel).
 *
 * Implements `J-GNC-LIVE-LAB.1.B` (PENDING_PLAN.md::R7.GNC-LIVE-LAB).
 * The mountable surface of the engine built in slice 1.A
 * (`useGncLiveComparison`). MVP scope, deliberately narrow:
 *
 *   * Range vs Altitude distinguishes three independent sources: the
 *     operator's current GNC trajectory, the no-control diagnostic baseline,
 *     and role-gated normative reference data from Reference Contract v2.
 *     An optional ideal feasibility rollout is separate validation evidence.
 *   * Diff strip with TWO KPIs — Miss + Apogee — read directly from
 *     `data.meta.*` (Rule #36: no fabricated values; an unresolved
 *     miss renders an explicit "—" sentinel).
 *   * Honest empty / loading / error states (Rule #13 + #36).
 *
 * The 3D scatter3d hero + the full chart band (accelerations, angular
 * rates, fin deflections, Mach/Q, α) land in slice 4
 * (`J-GNC-LIVE-LAB.CHARTS`). Gap A is now CLOSED — `mapRunResponse`
 * (sim.ts) forwards `omega_body`/`fin_deflections`/`mach`/`vel_ned`
 * per sample (the Python `SnapshotOut` carried them all along), so the
 * mini-chart helpers below already have the per-axis data they need.
 *
 * Wiring contract: the store owns the data + the cancellation tokens.
 * The layout (slice 1.B+ — `GncFlowView.vue`) is still the only place
 * that assembles `RunRequest`; this panel may only switch auto/manual
 * mode and fire the latest queued request. That keeps request building
 * single-sourced while giving the operator explicit run-budget control.
 *
 * Plotly is dynamic-imported on first mount (Page42Charts pattern) so
 * the ~3.5 MB bundle stays out of the initial paint budget.
 *
 * @req Rule #1 Rule #13 Rule #23 Rule #36 Rule #38 Rule #94
 */
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import type * as PlotlyTypes from "plotly.js-dist-min";
import {
  AlertTriangle,
  Bell,
  Database,
  Gauge,
  Hand,
  LineChart,
  Loader2,
  PanelRightOpen,
  Pin,
  PinOff,
  Play,
  RotateCcw,
  Scan,
  ScatterChart,
  Table2,
  X,
  ZoomIn,
} from "lucide-vue-next";

import { t, useLocale } from "@/i18n/useI18n";
import { loadPlotly } from "@/lib/plotly-loader";
import type {
  GncTraceSample,
  GncTraceVec3,
  ImpactEvent,
  NavigationSubsystemNodeHealthLite,
  SubsystemNodeHealthLite,
  TelemetryDataset,
  TelemetrySample,
} from "@/lib/mock-telemetry";
import {
  guidanceProgramTimeline,
  isAugmentedPnRun,
  zemNormSeries,
} from "@/lib/gncTerminalMetrics";
import { closestSampleIndex } from "@/lib/telemetry-index";
import {
  downsampleReferenceRowsForGncPlot,
  downsampleTelemetryForGncPlot,
  downsampleTraceForGncPlot,
  GNC_PLOTLY_POINT_BUDGET,
} from "@/lib/gncPlotlySampling";
import {
  deriveGncUnifiedEvents,
  type GncEngineeringEvent,
  type GncEngineeringEventDomain,
} from "@/lib/gncEngineeringEvents";
import {
  deriveGncAlertHierarchy,
  type GncAlertSeverity,
} from "@/lib/gncAlertHierarchy";
import { deriveReadinessSequence } from "@/lib/gncReadinessSequence";
import {
  GNC_CHART_PAGES,
  GNC_CHART_PRESETS,
  getPresetChartPages,
  type GncChartId,
  type GncChartPage,
} from "@/lib/gncChartContracts";
import {
  deriveGncMomentExplanation,
  type GncMomentEvidenceChartId,
} from "@/lib/gncMomentExplanation";
import {
  deriveGncIntervalAnalysis,
  type GncIntervalAnalysis,
  type GncIntervalLimitSummary,
  type GncIntervalMetricSummary,
  type GncIntervalRange,
} from "@/lib/gncIntervalAnalysis";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
import { useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import type { GuidanceOutputDomainName } from "@/types/gnc";
import type { GncWorkMode } from "@/types/gncOperatorInterface";
import RunWarningsBanner from "@/components/verify/RunWarningsBanner.vue";
import { useGncLiveLabSummary } from "@/composables/useGncLiveLabSummary";
import { useStabilityMarginsSweep } from "@/composables/useStabilityMarginsSweep";
import {
  MISSION_REFERENCE_TRACKING_CHANNELS,
  type MissionReferenceAttitudePoint,
  type MissionReferencePathPoint,
  type MissionReferenceTrackingChannelId,
} from "@/composers/missionReferenceSeries";
// J-MARGINS-MIGRATE §F.canvas — shared fin-authority limit written by the
// GncAccelSaturationCard; the guidance chart draws |a_cmd|(t) against it.
import { useSaturationAuthority } from "@/composables/useSaturationAuthority";
import {
  buildMomentInspectorSnapshot,
  useGncLinkedChartCursor,
} from "@/composables/useGncLinkedChartCursor";
import {
  deriveDiagnosisTimeMarkers,
  diagnosisMarkerColor,
  projectTimeOntoTrajectory,
  type GncDiagnosisTimeMarker,
} from "@/lib/gncTimeMarkers";
import {
  deriveSeriesEndNote,
  deriveTrajectoryLandmarks,
  type SeriesEndKind,
  type TrajectoryLandmark,
  type TrajectoryLandmarkKind,
} from "@/lib/gncTrajectoryLandmarks";
import { pluralKey } from "@/i18n/plural";
import {
  compareAtmospheres,
  isIsaProfile,
  type AtmosphereSensitivityResult,
} from "@/lib/atmosphere/sensitivity";
import {
  ATMOSPHERE_PROFILE_META,
  atmosphereProfileUsesExactLegacyEvaluator,
  type AtmosphereProfileId,
} from "@/lib/atmosphere/defaults";
import McapReferencePicker from "./McapReferencePicker.vue";
import GuidanceProgramEffectivePanel from "./GuidanceProgramEffectivePanel.vue";
import FrgExecutionCard from "./FrgExecutionCard.vue";
import GncSignalExplorer from "./GncSignalExplorer.vue";
import GncSubsystemHealthChain from "./GncSubsystemHealthChain.vue";
import GncAlertHierarchy from "./GncAlertHierarchy.vue";
import GncReadinessSequence from "./GncReadinessSequence.vue";
import GncChartCardHeader from "./GncChartCardHeader.vue";
import GncMomentInspector from "./GncMomentInspector.vue";
import GncEngineeringEventStrip from "./GncEngineeringEventStrip.vue";
import GncNavigationDiagnostics from "./GncNavigationDiagnostics.vue";
import GncNavigationValidityEvidence from "./GncNavigationValidityEvidence.vue";

const props = withDefaults(
  defineProps<{
    /** `canvas` hides the built-in command chrome when hosted by GncFlowView's cockpit shell. */
    chrome?: "full" | "canvas";
    activeWorkMode?: GncWorkMode;
    activeQuestion?: string;
  }>(),
  { chrome: "full", activeWorkMode: "readiness", activeQuestion: "" },
);
const locale = useLocale();

const emit = defineEmits<{
  /** M4 — operator clicked "go to field" on the error banner. */
  (e: "gotoSection", sectionId: string): void;
}>();

const lab = useGncLiveComparison();
const gnc = useGncStore();
const vehicleStore = useVehicleStore();
const missionStore = useSimulationScenarioStore();
const {
  apogeeText,
  bothEmpty,
  errorMessage,
  errorSectionId,
  errorFieldPath,
  labVerdict,
  labVerdictClass,
  missText,
  missLabel,
  referenceDisplayLabel,
  runWarnings,
} = useGncLiveLabSummary();

const showPanelChrome = computed<boolean>(() => props.chrome === "full");
const isCanvasChrome = computed<boolean>(() => props.chrome === "canvas");
const faultInjectionReport = computed(
  () => lab.currentRunResponse?.fault_injection ?? null,
);
const navigationValidityEvidence =
  computed<NavigationSubsystemNodeHealthLite | null>(() => {
    const node = lab.currentTrajectory?.meta?.subsystemHealth?.nodes.find(
      (candidate) => candidate.subsystem === "navigation",
    );
    return node?.subsystem === "navigation" ? node : null;
  });

// J-GNC-FAULT-CHIP — a run that injected NOTHING used to render the same dense
// seven-counter sentence ("armed 0 · triggered 0 · connected 0 · suppressed 0 ·
// overridden 0 · no effect 0 · unknown 0") in the same amber warning skin as a
// run where five faults fired. Two defects in one:
//
//   * Zero is not a finding. Every counter carried equal typographic weight, so
//     the "nothing happened" state was indistinguishable at a glance from a
//     real one. Only non-zero counters are rendered now.
//   * The amber skin was unconditional, so the card CLAIMED a warning condition
//     that did not exist (Rule #102 — the presentation must not assert more
//     than the data supports). The tone is now derived from `armed_count`.
const faultInjectionVerdict = computed<{
  tone: "clear" | "armed";
  summary: string;
} | null>(() => {
  const report = faultInjectionReport.value;
  if (!report) return null;
  if (report.armed_count === 0) {
    return { tone: "clear", summary: t("gncLiveLab.faultReportNone") };
  }
  const counters = [
    ["triggered", report.triggered_count],
    ["connected", report.connected_count],
    ["suppressed", report.suppressed_count],
    ["overridden", report.overridden_count],
    ["noEffect", report.no_effect_count],
    ["unknown", report.unknown_count],
  ] as const;
  return {
    tone: "armed",
    summary: [
      t("gncLiveLab.faultCounter.armed", { n: report.armed_count }),
      ...counters
        .filter(([, value]) => value > 0)
        .map(([key, value]) =>
          t(`gncLiveLab.faultCounter.${key}`, { n: value }),
        ),
    ].join(" · "),
  };
});

// M5 (J-GNC-LIVE-LAB.RUN-PROGRESS) — wall-clock elapsed for the running
// indicator, formatted to 1 decimal (e.g. "0.4", "12.3"). The store owns
// the raw seconds (`runElapsedSeconds`); the panel only formats.
const runElapsedLabel = computed<string>(() =>
  lab.runElapsedSeconds.toFixed(1),
);

const plotEl = ref<HTMLDivElement | null>(null);
const missionReferenceChannelEl = ref<HTMLDivElement | null>(null);
const missionRuntimeLateralEl = ref<HTMLDivElement | null>(null);
const missionRuntimeControlEl = ref<HTMLDivElement | null>(null);
// J-GNC-LIVE-LAB.CHARTS — chart hosts beyond the main Range/Altitude.
//   trajEl3d → 3D scatter3d (hero) — North/East/Up flight path.
//   accelEl  → acceleration g-load over time (signed, vector mag).
//   attEl    → Euler attitude (pitch, roll, yaw, deg).
//   omegaEl  → body-frame angular rates (rate-loop response).
//   finEl    → fin deflection sequence (actuator activity).
//   envEl    → Mach + dynamic pressure (flight envelope).
const trajEl3d = ref<HTMLDivElement | null>(null);
const accelEl = ref<HTMLDivElement | null>(null);
const attEl = ref<HTMLDivElement | null>(null);
const omegaEl = ref<HTMLDivElement | null>(null);
const finEl = ref<HTMLDivElement | null>(null);
const envEl = ref<HTMLDivElement | null>(null);
const guidanceEl = ref<HTMLDivElement | null>(null);
const controlEl = ref<HTMLDivElement | null>(null);
const actuatorTraceEl = ref<HTMLDivElement | null>(null);
const navHealthEl = ref<HTMLDivElement | null>(null);
const controllerDiagEl = ref<HTMLDivElement | null>(null);
// J-MARGINS-MIGRATE (B.1b) — GM/PM-over-time band host (diag page).
const marginsEl = ref<HTMLDivElement | null>(null);
const aeroCoeffEl = ref<HTMLDivElement | null>(null);
const bodyLoadsEl = ref<HTMLDivElement | null>(null);
// J-GNC-SURFACE Work A (terminal page) — guidance/CPA chart hosts.
const losRateEl = ref<HTMLDivElement | null>(null);
const tgoEl = ref<HTMLDivElement | null>(null);
const zemEl = ref<HTMLDivElement | null>(null);
const closingEl = ref<HTMLDivElement | null>(null);
const minRangeEl = ref<HTMLDivElement | null>(null);
const losRejEl = ref<HTMLDivElement | null>(null);
const programTimelineEl = ref<HTMLDivElement | null>(null);
// J-GNC-SURFACE Work C (sensor page) — measured-vs-truth chart hosts.
const seekerLosEl = ref<HTMLDivElement | null>(null);
const targetAccelEl = ref<HTMLDivElement | null>(null);
const sensorActuatorEl = ref<HTMLDivElement | null>(null);
const seekerGateEl = ref<HTMLDivElement | null>(null);
const plotlyReady = ref(false);
let plotly: typeof import("plotly.js-dist-min") | null = null;

// ── Palette + axis defaults (Page42Charts parity, Rule #23) ───────────
// Reusing the same constants the existing chart pages use so the dark
// theme stays consistent and a future palette update lands in one diff.
const PALETTE = {
  bg: "#060708",
  line: "#2A2D33",
  text: "#C2C9D8",
  textPrimary: "#F0F1F3",
  accent: "#4FB8D6",
  nominal: "#E5B94B",
  reference: "#8A929E", // lifted muted contrast for reference/axis readability
};

const TRANSPARENT_PLOT_SURFACE = "rgba(0,0,0,0)";

/**
 * Canvas charts live on one shared evidence field, so Plotly must not paint an
 * opaque rectangle inside every card. Full/document chrome keeps the original
 * opaque surface because it does not have that shared host field.
 */
function activePlotSurfaceColor(): string {
  return isCanvasChrome.value ? TRANSPARENT_PLOT_SURFACE : PALETTE.bg;
}

function plotSurfaceLayout(): Pick<
  PlotlyTypes.Layout,
  "paper_bgcolor" | "plot_bgcolor"
> {
  const surface = activePlotSurfaceColor();
  return { paper_bgcolor: surface, plot_bgcolor: surface };
}

const REFERENCE_LINE_DASH = "4px,3px";
const REFERENCE_DOT_DASH = "1px,3px";

function referenceLine(width: number, dash = REFERENCE_LINE_DASH) {
  return { color: PALETTE.reference, width, dash };
}

function missionReferenceLine(width: number, dash = "7px,3px") {
  return { color: PALETTE.nominal, width, dash };
}

const plotDataEmpty = computed<boolean>(
  () => bothEmpty.value && lab.missionReference === null,
);
const missionTrackingAvailableChannels =
  MISSION_REFERENCE_TRACKING_CHANNELS.filter(
    (channel) => channel.availableFromMissionArtifact,
  );
const missionTrackingRealizedOnlyChannels =
  MISSION_REFERENCE_TRACKING_CHANNELS.filter(
    (channel) => channel.artifactCoverage === "realized-reference",
  );
const missionTrackingUnavailableChannels =
  MISSION_REFERENCE_TRACKING_CHANNELS.filter(
    (channel) => channel.artifactCoverage === "unavailable",
  );
type MissionReferenceTabGroup = "attitude" | "flight" | "ned";
interface MissionReferenceTab {
  id: MissionReferenceTrackingChannelId;
  group: MissionReferenceTabGroup;
  label: string;
  unit: string;
  coverage: "paired" | "realized";
}
const MISSION_REFERENCE_TABS: ReadonlyArray<MissionReferenceTab> = [
  {
    id: "tetac_tetam",
    group: "attitude",
    label: "tetac ↔ tetam",
    unit: "deg",
    coverage: "paired",
  },
  {
    id: "psic_psim",
    group: "attitude",
    label: "psic ↔ psim",
    unit: "deg",
    coverage: "paired",
  },
  {
    id: "gamac_gamam",
    group: "attitude",
    label: "gamam · realized flight-path",
    unit: "deg",
    coverage: "realized",
  },
  {
    id: "range",
    group: "flight",
    label: "range",
    unit: "km",
    coverage: "realized",
  },
  {
    id: "altitude",
    group: "flight",
    label: "altitude",
    unit: "km",
    coverage: "realized",
  },
  {
    id: "speed_vm",
    group: "flight",
    label: "Vm · speed",
    unit: "m/s",
    coverage: "realized",
  },
  {
    id: "position_x",
    group: "ned",
    label: "Xm ↔ Xt",
    unit: "km N",
    coverage: "realized",
  },
  {
    id: "position_y",
    group: "ned",
    label: "Ym ↔ Yt",
    unit: "km E",
    coverage: "realized",
  },
  {
    id: "position_z",
    group: "ned",
    label: "Zm ↔ zm_c",
    unit: "km D",
    coverage: "realized",
  },
  {
    id: "vertical_speed_vz",
    group: "ned",
    label: "Vzm ↔ vzm_c",
    unit: "m/s D",
    coverage: "realized",
  },
] as const;
const activeMissionReferenceChannelId =
  ref<MissionReferenceTrackingChannelId>("tetac_tetam");
const activeMissionReferenceTab = computed<MissionReferenceTab>(() => {
  return (
    MISSION_REFERENCE_TABS.find(
      (tab) => tab.id === activeMissionReferenceChannelId.value,
    ) ?? MISSION_REFERENCE_TABS[0]!
  );
});
const missionReferenceTabGroups: ReadonlyArray<{
  id: MissionReferenceTabGroup;
  label: string;
}> = [
  { id: "attitude", label: "ATTITUDE" },
  { id: "flight", label: "FLIGHT" },
  { id: "ned", label: "NED" },
] as const;
function missionReferenceTabsForGroup(
  group: MissionReferenceTabGroup,
): ReadonlyArray<MissionReferenceTab> {
  return MISSION_REFERENCE_TABS.filter((tab) => tab.group === group);
}
const missionTrackingState = computed<
  "no-active" | "loading" | "error" | "partial"
>(() => {
  if (lab.missionReferenceLoading) return "loading";
  if (lab.missionReferenceError) return "error";
  if (lab.missionReference) return "partial";
  return "no-active";
});
const runtimeGuidancePackage = computed(
  () => lab.currentTrajectory?.meta.guidanceReferencePackage ?? null,
);
// J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — execution-derived reserve
// identity echoed on the run result (null on non-fused runs, Rule #36).
const runtimeFrgExecution = computed(
  () => lab.currentTrajectory?.meta.frgExecution ?? null,
);
function compactSha(value: string | undefined): string {
  return value ? value.slice(0, 12) : "—";
}

const baseAxis = {
  showgrid: true,
  gridcolor: PALETTE.line,
  gridwidth: 1,
  zeroline: false,
  linecolor: PALETTE.line,
  tickfont: {
    family: "JetBrains Mono, ui-monospace",
    size: 11,
    color: PALETTE.text,
  },
  titlefont: { family: "Inter", size: 12, color: PALETTE.text },
};

// ── J-GNC-LIVE-LAB.TELEM-REF — source picker + MCAP dialog state ──────
// The picker is local state on the panel (not the store) — opening the
// dialog should not invalidate the dataset or trigger a re-run. The
// store only sees `loadReferenceFromMcap` + `resetReferenceToSimNaked`.
const pickerOpen = ref<boolean>(false);

function onPickerLoaded(): void {
  // The store has already swapped `referenceTrajectory` + flipped
  // `referenceSource` to 'telemetry'. The panel closes the dialog.
  pickerOpen.value = false;
}

function onPickerClose(): void {
  pickerOpen.value = false;
}

async function onResetToSimNaked(): Promise<void> {
  // Source-resets ARE allowed mid-import — `resetReferenceToSimNaked`
  // is async + idempotent. The store re-runs the naked reference
  // simulation on its own.
  await lab.resetReferenceToSimNaked();
}

// ── Chart data shaping ────────────────────────────────────────────────

interface PlotSampleCache<T> {
  eventKey: string;
  rows: ReadonlyArray<T>;
}

const plotTelemetrySampleCache = new WeakMap<
  TelemetryDataset,
  PlotSampleCache<TelemetrySample>
>();
const plotTraceSampleCache = new WeakMap<
  TelemetryDataset,
  PlotSampleCache<GncTraceSample>
>();
const plotMissionPathCache = new WeakMap<
  MissionReferencePathPoint[],
  ReadonlyArray<MissionReferencePathPoint>
>();
const plotMissionAttitudeCache = new WeakMap<
  MissionReferenceAttitudePoint[],
  ReadonlyArray<MissionReferenceAttitudePoint>
>();

function plotEngineeringEventTimes(dataset: TelemetryDataset): number[] {
  const run =
    dataset === lab.currentTrajectory
      ? "current"
      : dataset === lab.referenceTrajectory
        ? "reference"
        : null;
  if (run === null) return [];
  return deriveGncUnifiedEvents(
    lab.currentTrajectory,
    lab.referenceTrajectory,
    { limits: lab.currentRunSidecars },
  )
    .events.filter((event) => event.run === run && Number.isFinite(event.timeS))
    .map((event) => event.timeS)
    .sort((left, right) => left - right);
}

function plotTelemetrySamples(
  dataset: TelemetryDataset,
): ReadonlyArray<TelemetrySample> {
  const eventTimes = plotEngineeringEventTimes(dataset);
  const eventKey = eventTimes.join(",");
  const cached = plotTelemetrySampleCache.get(dataset);
  if (cached?.eventKey === eventKey) return cached.rows;
  const sampled = downsampleTelemetryForGncPlot(
    dataset,
    GNC_PLOTLY_POINT_BUDGET,
    eventTimes,
  );
  plotTelemetrySampleCache.set(dataset, { eventKey, rows: sampled });
  return sampled;
}

function plotTraceSamples(
  dataset: TelemetryDataset,
): ReadonlyArray<GncTraceSample> {
  const eventTimes = plotEngineeringEventTimes(dataset);
  const eventKey = eventTimes.join(",");
  const cached = plotTraceSampleCache.get(dataset);
  if (cached?.eventKey === eventKey) return cached.rows;
  const sampled = downsampleTraceForGncPlot(
    dataset,
    GNC_PLOTLY_POINT_BUDGET,
    eventTimes,
  );
  plotTraceSampleCache.set(dataset, { eventKey, rows: sampled });
  return sampled;
}

function plotMissionPath(
  rows: MissionReferencePathPoint[],
): ReadonlyArray<MissionReferencePathPoint> {
  const cached = plotMissionPathCache.get(rows);
  if (cached) return cached;
  const sampled = downsampleReferenceRowsForGncPlot(rows);
  plotMissionPathCache.set(rows, sampled);
  return sampled;
}

function plotMissionAttitude(
  rows: MissionReferenceAttitudePoint[],
): ReadonlyArray<MissionReferenceAttitudePoint> {
  const cached = plotMissionAttitudeCache.get(rows);
  if (cached) return cached;
  const sampled = downsampleReferenceRowsForGncPlot(rows);
  plotMissionAttitudeCache.set(rows, sampled);
  return sampled;
}

/**
 * Compute (range_km, alt_km) pairs from a telemetry dataset. Range is
 * the ground-track distance `sqrt(north² + east²)` so the chart shows
 * the trajectory's downrange profile regardless of heading. The fields
 * `north_m` + `east_m` were preserved by `mapRunResponse` in
 * J-AIR.6.3/6.4 (telemetry layer kept the horizontal NED so 3D replay
 * + air-launch readouts work). Samples without a complete finite spatial
 * position are omitted rather than projected onto the launch axis.
 */
function trajectoryXY(dataset: TelemetryDataset): {
  rangeKm: number[];
  altKm: number[];
  timeS: number[];
} {
  const rangeKm: number[] = [];
  const altKm: number[] = [];
  const timeS: number[] = [];
  for (const sample of plotTelemetrySamples(dataset)) {
    const northM = sample.north_m;
    const eastM = sample.east_m;
    if (
      !Number.isFinite(sample.t) ||
      !Number.isFinite(sample.alt) ||
      !Number.isFinite(northM) ||
      !Number.isFinite(eastM)
    ) {
      continue;
    }
    rangeKm.push(Math.hypot(northM!, eastM!) / 1000);
    altKm.push(sample.alt / 1000);
    timeS.push(sample.t);
  }
  return { rangeKm, altKm, timeS };
}

function quaternionToEulerDeg(q: [number, number, number, number]): {
  roll: number;
  pitch: number;
  yaw: number;
} {
  const [w, x, y, z] = q;
  const roll = Math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y));
  const sinPitch = Math.max(-1, Math.min(1, 2 * (w * y - z * x)));
  const pitch = Math.asin(sinPitch);
  const yaw = Math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z));
  const radToDeg = 180 / Math.PI;
  return {
    roll: roll * radToDeg,
    pitch: pitch * radToDeg,
    yaw: yaw * radToDeg,
  };
}

const GUIDANCE_COMMAND_DOMAIN_ORDER: readonly GuidanceOutputDomainName[] = [
  "acceleration_ned",
  "attitude_quaternion",
  "body_rate",
  "angular_acceleration_body",
  "altitude_setpoint",
  "thrust",
  "direct_fin",
] as const;

const selectedGuidanceCommandDomain =
  ref<GuidanceOutputDomainName>("acceleration_ned");

function traceHasGuidanceCommand(
  dataset: TelemetryDataset | null,
  domain: GuidanceOutputDomainName,
): boolean {
  if (!dataset) return false;
  return traceSamples(dataset).some((sample) => {
    const guidance = sample.guidance;
    switch (domain) {
      case "acceleration_ned":
        return guidance.has_accel_cmd;
      case "attitude_quaternion":
        return guidance.has_quat_cmd;
      case "body_rate":
        return guidance.has_omega_cmd;
      case "angular_acceleration_body":
        return guidance.has_angular_accel_cmd;
      case "altitude_setpoint":
        return guidance.has_alt_setpoint === true;
      case "thrust":
        return guidance.has_thrust_cmd;
      case "direct_fin":
        return guidance.has_fin_cmd_direct === true;
    }
  });
}

const availableGuidanceCommandDomains = computed<GuidanceOutputDomainName[]>(
  () => {
    return GUIDANCE_COMMAND_DOMAIN_ORDER.filter(
      (domain) =>
        traceHasGuidanceCommand(lab.referenceTrajectory, domain) ||
        traceHasGuidanceCommand(lab.currentTrajectory, domain),
    );
  },
);

function guidanceCommandDomainLabel(domain: GuidanceOutputDomainName): string {
  const labels: Record<GuidanceOutputDomainName, string> = {
    acceleration_ned: "acceleration NED",
    attitude_quaternion: "attitude quaternion",
    body_rate: "body rate",
    angular_acceleration_body: "angular acceleration",
    altitude_setpoint: "altitude setpoint",
    thrust: "thrust",
    direct_fin: "direct fin",
  };
  return labels[domain];
}

watch(
  availableGuidanceCommandDomains,
  (domains) => {
    if (domains.length === 0) return;
    if (!domains.includes(selectedGuidanceCommandDomain.value)) {
      selectedGuidanceCommandDomain.value = domains[0]!;
    }
  },
  { immediate: true },
);

function hostPlotHeight(
  el: HTMLDivElement | null,
  fallback: number,
  minHeight: number,
): number {
  if (!isCanvasChrome.value || !el) return fallback;
  const measured = el.clientHeight || el.getBoundingClientRect().height;
  return Math.max(minHeight, Math.floor(measured || fallback));
}

function buildLayout(): Partial<PlotlyTypes.Layout> {
  const compact = isCanvasChrome.value;
  return {
    ...plotSurfaceLayout(),
    autosize: true,
    margin: compact
      ? { t: 4, r: 8, b: 26, l: 44 }
      : { t: 16, r: 16, b: 40, l: 56 },
    showlegend: false,
    xaxis: {
      ...baseAxis,
      title: { text: t("gncLiveLab.axisRange"), font: baseAxis.titlefont },
    },
    yaxis: {
      ...baseAxis,
      title: { text: t("gncLiveLab.axisAlt"), font: baseAxis.titlefont },
    },
    height: hostPlotHeight(plotEl.value, 320, 136),
  };
}

function buildTraces(): PlotlyTypes.Data[] {
  const traces: PlotlyTypes.Data[] = [];
  if (lab.missionReference !== null) {
    const missionPath = plotMissionPath(lab.missionReference.path);
    traces.push({
      x: missionPath.map((sample) => sample.horizontalRangeM / 1000),
      y: missionPath.map((sample) => sample.altitudeM / 1000),
      type: "scatter",
      mode: "lines",
      line: missionReferenceLine(2.25),
      customdata: missionPath.map((sample) => sample.timeS),
      hovertemplate: `%{x:.1f} km · %{y:.1f} km · t=%{customdata:.2f}s<extra>${lab.missionReference.label}</extra>`,
      name: lab.missionReference.label,
    } as unknown as PlotlyTypes.Data);
  }
  // Reference first so the cyan current line paints on top.
  if (lab.referenceTrajectory !== null) {
    const { rangeKm, altKm, timeS } = trajectoryXY(lab.referenceTrajectory);
    traces.push({
      x: rangeKm,
      y: altKm,
      type: "scatter",
      mode: "lines",
      line: referenceLine(2),
      customdata: timeS,
      meta: { cursorDataset: "reference" },
      // `t` was already carried in customdata for the linked cursor but was
      // never SHOWN: on a range-vs-altitude chart the operator otherwise has no
      // way to relate a point to the seconds quoted by the diagnosis rail.
      hovertemplate:
        "%{x:.1f} km · %{y:.1f} km · t=%{customdata:.3f} s<extra></extra>",
      name: referenceDisplayLabel.value,
    } as unknown as PlotlyTypes.Data);
  }
  if (lab.currentTrajectory !== null) {
    const { rangeKm, altKm, timeS } = trajectoryXY(lab.currentTrajectory);
    traces.push({
      x: rangeKm,
      y: altKm,
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.accent, width: 2.5 },
      customdata: timeS,
      meta: { cursorDataset: "current" },
      hovertemplate:
        "%{x:.1f} km · %{y:.1f} km · t=%{customdata:.3f} s<extra></extra>",
      name: t("gncLiveLab.legendCurrent"),
    } as unknown as PlotlyTypes.Data);
  }
  traces.push(...diagnosisOnsetTrajectoryTraces());
  traces.push(
    ...trajectoryLandmarkTraces(lab.currentTrajectory, "current"),
    ...trajectoryLandmarkTraces(lab.referenceTrajectory, "reference"),
  );
  return traces;
}

const LANDMARK_SYMBOL: Record<TrajectoryLandmarkKind, string> = {
  apogee: "triangle-up",
  "max-q": "diamond",
  "stage-event": "square",
};

function landmarkShortLabel(landmark: TrajectoryLandmark): string {
  if (landmark.kind === "apogee") return t("gncLiveLab.landmark.apogee");
  if (landmark.kind === "max-q") return t("gncLiveLab.landmark.maxQ");
  return t("gncLiveLab.landmark.stageEvent");
}

function landmarkHoverText(landmark: TrajectoryLandmark): string {
  if (landmark.kind === "apogee") {
    return t("gncLiveLab.landmark.apogeeHover", {
      value: (landmark.value ?? 0).toFixed(landmark.decimals),
      time: landmark.timeS.toFixed(3),
    });
  }
  if (landmark.kind === "max-q") {
    return t("gncLiveLab.landmark.maxQHover", {
      value: (landmark.value ?? 0).toFixed(landmark.decimals),
      time: landmark.timeS.toFixed(3),
    });
  }
  return t("gncLiveLab.landmark.stageEventHover", {
    time: landmark.timeS.toFixed(3),
  });
}

const SERIES_END_SHORT_KEY: Record<SeriesEndKind, string> = {
  ground_impact: "gncLiveLab.seriesEnd.groundImpactShort",
  target_intercept: "gncLiveLab.seriesEnd.targetInterceptShort",
  failed: "gncLiveLab.seriesEnd.failedShort",
  horizon: "gncLiveLab.seriesEnd.horizonShort",
  unpublished: "gncLiveLab.seriesEnd.unpublishedShort",
};

/**
 * Flight landmarks + the end-of-series note, drawn ON each plotted path.
 *
 * The chart previously carried two bare polylines. Apogee, max-Q and stage
 * events are published per run but appeared nowhere, and — the failure the
 * operator actually trips over — nothing said WHY the no-control baseline stops
 * far short of the guided run. A line that just ends reads as truncated data;
 * labelled "Ground impact" it reads as the comparison it is (Rule #88).
 *
 * The reference series gets the same treatment in its own muted hue so the two
 * ends are directly comparable without competing for attention.
 */
function trajectoryLandmarkTraces(
  dataset: TelemetryDataset | null,
  run: "current" | "reference",
): PlotlyTypes.Data[] {
  if (dataset === null) return [];
  const isCurrent = run === "current";
  const color = isCurrent ? PALETTE.textPrimary : PALETTE.reference;
  const traces: PlotlyTypes.Data[] = [];

  const landmarks = deriveTrajectoryLandmarks(dataset);
  if (landmarks.length > 0) {
    traces.push({
      x: landmarks.map((landmark) => landmark.rangeKm),
      y: landmarks.map((landmark) => landmark.altKm),
      type: "scatter",
      mode: "markers+text",
      // Labels only on the current run: repeating them for the baseline would
      // double the ink on a chart whose whole problem was wasted space.
      text: isCurrent ? landmarks.map(landmarkShortLabel) : undefined,
      textposition: "top center",
      textfont: {
        family: "JetBrains Mono, ui-monospace",
        size: 8,
        color: PALETTE.text,
      },
      marker: {
        size: isCurrent ? 7 : 5,
        symbol: landmarks.map((landmark) => LANDMARK_SYMBOL[landmark.kind]),
        color: "rgba(0,0,0,0)",
        line: { color, width: 1.4 },
      },
      customdata: landmarks.map((landmark) => landmark.timeS),
      hovertext: landmarks.map(landmarkHoverText),
      hovertemplate: "%{hovertext}<extra></extra>",
      showlegend: false,
      name: `${run} landmarks`,
      meta: { cursorDataset: run, trajectoryLandmarks: true },
    } as unknown as PlotlyTypes.Data);
  }

  const endNote = deriveSeriesEndNote(dataset);
  if (endNote !== null) {
    const label = t(`gncLiveLab.seriesEnd.${endNote.kind}`);
    const hover =
      endNote.reason === null
        ? t("gncLiveLab.seriesEnd.hover", {
            label,
            time: endNote.timeS.toFixed(3),
            range: endNote.rangeKm.toFixed(2),
          })
        : t("gncLiveLab.seriesEnd.hoverWithReason", {
            label,
            time: endNote.timeS.toFixed(3),
            range: endNote.rangeKm.toFixed(2),
            reason: endNote.reason,
          });
    traces.push({
      x: [endNote.rangeKm],
      y: [endNote.altKm],
      type: "scatter",
      mode: "markers+text",
      text: [t(SERIES_END_SHORT_KEY[endNote.kind])],
      textposition: isCurrent ? "top right" : "bottom right",
      textfont: {
        family: "JetBrains Mono, ui-monospace",
        size: 8,
        color,
      },
      marker: {
        size: 7,
        symbol: "x-thin",
        color,
        line: { color, width: 1.6 },
      },
      customdata: [endNote.timeS],
      hovertext: [hover],
      hovertemplate: "%{hovertext}<extra></extra>",
      showlegend: false,
      name: `${run} end`,
      meta: { cursorDataset: run, seriesEnd: true },
    } as unknown as PlotlyTypes.Data);
  }

  return traces;
}

/**
 * Diagnosis onsets projected onto the flown path.
 *
 * The trajectory chart's x-axis is range, so a `t (s)` rule is meaningless
 * here — the instant is instead resolved to the sample the vehicle actually
 * occupied and drawn as a labelled point ON the current trajectory. This is
 * what lets an operator see WHERE the vehicle was when the rail says
 * navigation degraded at t=4.701 s. Onsets that cannot be projected (no finite
 * position at that time) are dropped rather than pinned to the origin.
 */
function diagnosisOnsetTrajectoryTraces(): PlotlyTypes.Data[] {
  const onsets = diagnosisTimeMarkers.value;
  if (onsets.length === 0 || lab.currentTrajectory === null) return [];
  const rangeKm: number[] = [];
  const altKm: number[] = [];
  const labels: string[] = [];
  const hover: string[] = [];
  const colors: string[] = [];
  for (const onset of onsets) {
    const projected = projectTimeOntoTrajectory(
      lab.currentTrajectory,
      onset.timeS,
    );
    if (!projected) continue;
    rangeKm.push(projected.rangeKm);
    altKm.push(projected.altKm);
    labels.push(diagnosisOnsetAnnotationText(onset));
    hover.push(
      `${diagnosisSubsystemLabel(onset)} · t=${onset.timeS.toFixed(3)} s`,
    );
    colors.push(diagnosisMarkerColor(onset.status));
  }
  if (rangeKm.length === 0) return [];
  return [
    {
      x: rangeKm,
      y: altKm,
      type: "scatter",
      mode: "markers+text",
      text: labels,
      textposition: "top center",
      textfont: {
        family: "JetBrains Mono, ui-monospace",
        size: 8,
        color: PALETTE.text,
      },
      marker: {
        size: 8,
        symbol: "x-thin",
        color: colors,
        line: { color: colors, width: 1.75 },
      },
      customdata: onsets.map((onset) => onset.timeS),
      hovertemplate: "%{hovertext}<extra></extra>",
      hovertext: hover,
      showlegend: false,
      name: "diagnosis onsets",
      meta: { cursorDataset: "current", diagnosisOnsets: true },
    } as unknown as PlotlyTypes.Data,
  ];
}

async function ensurePlotly() {
  if (plotly) return plotly;
  plotly = await loadPlotly();
  plotlyReady.value = true;
  return plotly;
}

// J-GNC-SURFACE — `terminal` (Work A, guidance/CPA curves) + `sensor`
// (Work C, measured-vs-truth overlays) are APPENDED so the existing
// next-page cycle still lands `aero` at index 3 (mount tests click a
// fixed number of times — Rule #20 no regression). Both pages self-hide
// their charts when the run carried no closed-loop trace (Rule #36).
type ChartPage = GncChartPage;
const CHART_PAGES: ReadonlyArray<ChartPage> = GNC_CHART_PAGES;
// The Mission-reference tracking group is the first/default page so its plots
// open at full width instead of being squeezed into the persistent top band
// (J-GNC-LIVE-LAB.REFERENCE-TAB). In `full` chrome every page renders anyway,
// so the persistent-reference-plots contract is unchanged.
const activePreset = computed(() => GNC_CHART_PRESETS[props.activeWorkMode]);
const activeChartPage = ref<ChartPage>(activePreset.value.initialPage);
// J-GNC-UI-04 — the active work-mode preset is the question being asked, so a
// mode change navigates the chart band to that preset's landing page. This is
// the preset acting as a question selector, not a per-mode dashboard clone
// (design principle §14). Manual chart-page selection within a mode is left
// untouched until the operator changes the mode again.
watch(
  () => props.activeWorkMode,
  () => {
    activeChartPage.value = activePreset.value.initialPage;
  },
);
// J-GNC-UI-04 — event domains the active preset asks about; the event strip
// keeps time order but marks these as priority for the current question.
const emphasizedEventDomains = computed<
  ReadonlyArray<GncEngineeringEventDomain>
>(
  () =>
    activePreset.value
      .emphasizedEventDomains as ReadonlyArray<GncEngineeringEventDomain>,
);

// J-GNC-NAV-COLLAPSE — the strip used to render seven equally-weighted tabs in
// a fixed order, so it read as a navigation level of its own competing with the
// work-mode tabs. It is instead the CONTENT of the active mode: the preset's
// own pages lead the row at full weight, the rest follow after a divider at
// reduced weight.
//
// Deliberately NOT an overflow menu. Horizontal space in this row was never the
// constraint (the vertical stack was, and that is fixed by hosting the
// Charts/Data switch here). Diagnosis is exploratory — the operator does not
// know in advance which page holds the answer — so costing a click to reach
// `aero` or `terminal` mid-diagnosis would be a real regression. Every page
// stays one click away; only the emphasis and order change.
const primaryChartPages = computed<ReadonlyArray<ChartPage>>(() =>
  getPresetChartPages(props.activeWorkMode),
);
const orderedChartPages = computed<ReadonlyArray<ChartPage>>(() => [
  ...primaryChartPages.value,
  ...CHART_PAGES.filter((page) => !primaryChartPages.value.includes(page)),
]);
function isPresetChartPage(page: ChartPage): boolean {
  return primaryChartPages.value.includes(page);
}

// Canvas evidence cards become a single-row, full-width scroller below the
// large-screen chart-grid breakpoint. This guarantees that a technical plot
// keeps enough width for its axes instead of being squeezed into three tiny
// columns by the cockpit shell. At `lg`, Overview becomes a balanced two by
// three evidence matrix; the dedicated 3D page spans that complete matrix.
// Analysis overlays this workspace unless the operator explicitly pins it on
// a sufficiently wide screen.
const CANVAS_EVIDENCE_CARD_CLASS =
  "canvas-evidence-card relative flex min-h-0 w-[calc(100%-0.5rem)] min-w-[11.25rem] shrink-0 snap-start flex-col overflow-hidden border border-transparent bg-black/[0.10] p-2 lg:w-auto lg:min-w-0 lg:shrink lg:bg-transparent";
const CANVAS_TRAJECTORY_CARD_CLASS = `${CANVAS_EVIDENCE_CARD_CLASS} lg:col-span-full lg:row-span-3`;
const CANVAS_CHART_RAIL_CLASS =
  "relative flex h-[18rem] min-h-[18rem] min-w-0 shrink-0 snap-x snap-mandatory gap-2 overflow-x-auto overflow-y-hidden bg-black/[0.06] [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-width:thin] [&>div]:w-[calc(100%-0.5rem)] [&>div]:min-w-[11.25rem] [&>div]:shrink-0 [&>div]:snap-start lg:grid lg:h-[28rem] lg:min-h-[28rem] lg:snap-none lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1fr)] lg:grid-rows-[repeat(3,minmax(0,1fr))] lg:overflow-hidden lg:[&>div]:w-auto lg:[&>div]:min-w-0 lg:[&>div]:shrink";
const CANVAS_OVERVIEW_RAIL_CLASS =
  "relative flex h-[18rem] min-h-[18rem] min-w-0 shrink-0 snap-x snap-mandatory gap-2 overflow-x-auto overflow-y-hidden bg-black/[0.06] [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-width:thin] [&>div]:w-[calc(100%-0.5rem)] [&>div]:min-w-[11.25rem] [&>div]:shrink-0 [&>div]:snap-start lg:grid lg:h-[36rem] lg:min-h-[36rem] lg:snap-none lg:grid-cols-[repeat(2,minmax(0,1fr))] lg:grid-rows-[repeat(3,minmax(0,1fr))] lg:overflow-hidden lg:[&>div]:w-auto lg:[&>div]:min-w-0 lg:[&>div]:shrink";
// Diagnostic cards are not uniform plots: Navigation Health carries a
// backend-owned evidence band plus the time-series plot. Give that card an
// explicit full-width desktop row and a taller, page-local mobile rail so the
// evidence can never consume Plotly's drawing height. This does not alter the
// compact 18/28-rem contract used by the other chart pages.
const CANVAS_DIAGNOSTIC_RAIL_CLASS =
  "relative flex h-[44rem] min-h-[44rem] min-w-0 shrink-0 snap-x snap-mandatory gap-2 overflow-x-auto overflow-y-hidden bg-black/[0.06] [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-width:thin] [&>div]:w-[calc(100%-0.5rem)] [&>div]:min-w-[11.25rem] [&>div]:shrink-0 [&>div]:snap-start lg:grid lg:h-[58rem] lg:min-h-[58rem] lg:snap-none lg:grid-cols-[repeat(3,minmax(0,1fr))] lg:grid-rows-[minmax(14rem,1fr)_minmax(30rem,auto)_minmax(12rem,1fr)] lg:overflow-hidden lg:[&>div]:w-auto lg:[&>div]:min-w-0 lg:[&>div]:shrink";

type ChartId = GncChartId;

type FocusTool = "zoom" | "pan";

interface ChartDefinition {
  id: ChartId;
  page: ChartPage;
  titleKey: string;
  host: typeof plotEl;
  is3d?: boolean;
  cursorMode?: "time" | "trajectory2d" | "trajectory3d";
  alsoVisibleOn?: ReadonlyArray<ChartPage>;
  alwaysVisible?: boolean;
}

const CHART_DEFINITIONS: ReadonlyArray<ChartDefinition> = [
  {
    id: "range-altitude",
    page: "overview",
    titleKey: "mainChartTitle",
    host: plotEl,
    cursorMode: "trajectory2d",
    alwaysVisible: true,
  },
  {
    id: "trajectory-3d",
    page: "trajectory",
    titleKey: "hero3dTitle",
    host: trajEl3d,
    is3d: true,
    cursorMode: "trajectory3d",
  },
  { id: "accel", page: "overview", titleKey: "miniAccelTitle", host: accelEl },
  {
    id: "attitude",
    page: "overview",
    titleKey: "miniAttitudeTitle",
    host: attEl,
  },
  {
    id: "omega",
    page: "gnc",
    titleKey: "miniOmegaTitle",
    host: omegaEl,
    alsoVisibleOn: ["overview"],
  },
  {
    id: "fins",
    page: "gnc",
    titleKey: "miniFinTitle",
    host: finEl,
    alsoVisibleOn: ["overview"],
  },
  {
    id: "guidance",
    page: "gnc",
    titleKey: "miniGuidanceTitle",
    host: guidanceEl,
  },
  { id: "control", page: "gnc", titleKey: "miniControlTitle", host: controlEl },
  {
    id: "actuator-trace",
    page: "gnc",
    titleKey: "miniActuatorTraceTitle",
    host: actuatorTraceEl,
  },
  {
    id: "nav-health",
    page: "diag",
    titleKey: "miniNavHealthTitle",
    host: navHealthEl,
  },
  {
    id: "controller-diag",
    page: "diag",
    titleKey: "miniControllerDiagTitle",
    host: controllerDiagEl,
  },
  {
    id: "margins",
    page: "diag",
    titleKey: "miniMarginsTitle",
    host: marginsEl,
  },
  {
    id: "environment",
    page: "aero",
    titleKey: "miniEnvTitle",
    host: envEl,
    alsoVisibleOn: ["overview"],
  },
  {
    id: "aero-coeff",
    page: "aero",
    titleKey: "miniAeroCoeffTitle",
    host: aeroCoeffEl,
  },
  {
    id: "body-loads",
    page: "aero",
    titleKey: "miniBodyLoadsTitle",
    host: bodyLoadsEl,
    alsoVisibleOn: ["overview"],
  },
  {
    id: "los-rate",
    page: "terminal",
    titleKey: "miniLosRateTitle",
    host: losRateEl,
  },
  { id: "zem", page: "terminal", titleKey: "miniZemTitle", host: zemEl },
  { id: "tgo", page: "terminal", titleKey: "miniTgoTitle", host: tgoEl },
  {
    id: "closing",
    page: "terminal",
    titleKey: "miniClosingTitle",
    host: closingEl,
  },
  {
    id: "min-range",
    page: "terminal",
    titleKey: "miniMinRangeTitle",
    host: minRangeEl,
  },
  {
    id: "los-rejections",
    page: "terminal",
    titleKey: "miniLosRejTitle",
    host: losRejEl,
  },
  {
    id: "program-timeline",
    page: "terminal",
    titleKey: "miniProgramTimelineTitle",
    host: programTimelineEl,
  },
  {
    id: "seeker-los",
    page: "sensor",
    titleKey: "miniSeekerLosTitle",
    host: seekerLosEl,
  },
  {
    id: "target-accel",
    page: "sensor",
    titleKey: "miniTargetAccelTitle",
    host: targetAccelEl,
  },
  {
    id: "sensor-actuator",
    page: "sensor",
    titleKey: "miniSensorActuatorTitle",
    host: sensorActuatorEl,
  },
  {
    id: "seeker-gate",
    page: "sensor",
    titleKey: "miniSeekerGateTitle",
    host: seekerGateEl,
  },
  // Mission-reference tracking plots — registered so they get the same
  // expand/zoom/pan/reset focus workspace as every other chart
  // (J-GNC-LIVE-LAB.REFERENCE-TAB). Their titleKey resolves through
  // chartTitle() -> t(`gncLiveLab.${titleKey}`), reusing the existing
  // missionReference.* strings.
  {
    id: "mission-reference-channel",
    page: "reference",
    titleKey: "missionReference.detailsTitle",
    host: missionReferenceChannelEl,
  },
  {
    id: "mission-runtime-lateral",
    page: "reference",
    titleKey: "missionReference.runtimeLateral",
    host: missionRuntimeLateralEl,
  },
  {
    id: "mission-runtime-control",
    page: "reference",
    titleKey: "missionReference.runtimeControl",
    host: missionRuntimeControlEl,
  },
];
// All registered chart roots may legitimately be visible in `chrome=full`;
// the separate focus workspace may add one more. This is a hard production
// budget, not a test-only threshold.
const GNC_LIVE_PLOT_ROOT_BUDGET = CHART_DEFINITIONS.length + 1;
const livePlotRootCount = ref(0);
const livePlotHosts = new Set<HTMLDivElement>();

const focusedChartId = ref<ChartId | null>(null);
const focusTool = ref<FocusTool>("zoom");
const focusPlotEl = ref<HTMLDivElement | null>(null);
const focusWorkspaceEl = ref<HTMLElement | null>(null);
const focusZoomButtonEl = ref<HTMLButtonElement | null>(null);
const FOCUS_LAYER_LIMIT = 2;
const focusedLayerIds = ref<ChartId[]>([]);
const analysisDockScrollEl = ref<HTMLDivElement | null>(null);
const analysisDrawerEl = ref<HTMLElement | null>(null);
const analysisDrawerTriggerEl = ref<HTMLButtonElement | null>(null);
const alertsInspectorEl = ref<HTMLElement | null>(null);
const alertsInspectorTriggerEl = ref<HTMLButtonElement | null>(null);
const chartAnalysisLayoutEl = ref<HTMLDivElement | null>(null);
const chartPrimaryWorkspaceEl = ref<HTMLDivElement | null>(null);
const mobileAnalysisExpanded = ref(false);
const panelRootEl = ref<HTMLElement | null>(null);
const analysisDrawerOpen = ref(false);
const analysisDrawerPinned = ref(false);
const analysisDrawerAutoOpened = ref(false);
const analysisDrawerWidthPx = ref(480);
const alertsInspectorOpen = ref(false);
const alertsInspectorWidthPx = ref(480);
const analysisLayoutWidthPx = ref(0);
const analysisViewportWidthPx = ref(
  typeof window === "undefined" ? 0 : window.innerWidth,
);
const ANALYSIS_DRAWER_MIN_WIDTH_PX = 360;
const ANALYSIS_DRAWER_MAX_WIDTH_PX = 640;
const ANALYSIS_DRAWER_DESKTOP_MIN_PX = 1280;
const ANALYSIS_DRAWER_PIN_MIN_PX = 1500;
const ANALYSIS_DRAWER_KEYBOARD_STEP_PX = 24;
const ALERTS_INSPECTOR_MIN_WIDTH_PX = 360;
const ALERTS_INSPECTOR_MAX_WIDTH_PX = 640;
const ALERTS_INSPECTOR_KEYBOARD_STEP_PX = 24;
let analysisLayoutResizeObserver: ResizeObserver | null = null;
let analysisResizeStartClientX = 0;
let analysisResizeStartWidthPx = 0;
let analysisResizeActive = false;
let alertsResizeStartClientX = 0;
let alertsResizeStartWidthPx = 0;
let alertsResizeActive = false;
let focusReturnEl: HTMLElement | null = null;
let focusedChartRenderRevision = 0;
let focusedChartRenderTail: Promise<void> = Promise.resolve();
const linkedCursor = useGncLinkedChartCursor();
const cursorPinned = computed<boolean>(() => linkedCursor.pinned.value);
const currentNavigationTrace = computed<readonly GncTraceSample[]>(
  () => lab.currentTrajectory?.gncTrace ?? [],
);
const referenceNavigationTrace = computed<readonly GncTraceSample[]>(
  () => lab.referenceTrajectory?.gncTrace ?? [],
);
const activeEngineeringEventId = linkedCursor.selectedEventId;
const rangeAnalysisArmed = ref(false);
const pendingRangeStartS = ref<number | null>(null);
const selectedRange = ref<GncIntervalRange | null>(null);
type IntervalDockTab = "summary" | "metrics" | "limits" | "phases";
const activeIntervalDockTab = ref<IntervalDockTab>("summary");
const focusedChartDefinition = computed<ChartDefinition | null>(
  () =>
    CHART_DEFINITIONS.find((chart) => chart.id === focusedChartId.value) ??
    null,
);
const focusedChartTitle = computed<string>(() => {
  const chart = focusedChartDefinition.value;
  if (chart?.id === "mission-reference-channel") {
    return `${activeMissionReferenceTab.value.label} · ${activeMissionReferenceTab.value.unit}`;
  }
  return chart ? t(`gncLiveLab.${chart.titleKey}`) : "";
});
const focusedLayerCharts = computed<ChartDefinition[]>(() =>
  focusedLayerIds.value
    .map((id) => CHART_DEFINITIONS.find((chart) => chart.id === id) ?? null)
    .filter((chart): chart is ChartDefinition => chart !== null),
);
const focusedLayerCandidates = computed<ChartDefinition[]>(() =>
  CHART_DEFINITIONS.filter(
    (chart) =>
      chart.id !== focusedChartId.value &&
      !chart.is3d &&
      !focusedLayerIds.value.includes(chart.id) &&
      focusedLayerIds.value.length < FOCUS_LAYER_LIMIT &&
      renderedChartHasData(chart),
  ),
);

type DisplayMode = "charts" | "data" | "explore";
const displayMode = ref<DisplayMode>("charts");

function fallbackDatasetIdentity(
  role: "current" | "reference",
  dataset: TelemetryDataset | null,
): string {
  if (!dataset) return `${role}:unavailable`;
  const first = dataset.samples.find((sample) => Number.isFinite(sample.t))?.t;
  const last = [...dataset.samples]
    .reverse()
    .find((sample) => Number.isFinite(sample.t))?.t;
  return `${role}:samples:${dataset.samples.length}:${first ?? 0}:${last ?? dataset.meta.durationSec ?? 0}`;
}

function exportIdentityKey(
  role: "current" | "reference",
  identity: typeof lab.currentExportIdentity,
  dataset: TelemetryDataset | null,
): string {
  const value = identity;
  if (value?.source_kind === "mcap") {
    return `${role}:mcap:${value.archive.archive_id}`;
  }
  if (value?.source_kind === "simulation") {
    return `${role}:simulation:${
      value.run_snapshot?.request_hash ?? value.preset
    }`;
  }
  return fallbackDatasetIdentity(role, dataset);
}

const currentRunIdentity = computed(() =>
  exportIdentityKey(
    "current",
    lab.currentExportIdentity,
    lab.currentTrajectory,
  ),
);
const referenceRunIdentity = computed(() =>
  exportIdentityKey(
    "reference",
    lab.referenceExportIdentity,
    lab.referenceTrajectory,
  ),
);
function chartPageVisible(page: ChartPage): boolean {
  if (displayMode.value !== "charts") return false;
  return showPanelChrome.value || activeChartPage.value === page;
}

function chartPagesVisible(...pages: ChartPage[]): boolean {
  if (displayMode.value !== "charts") return false;
  return showPanelChrome.value || pages.includes(activeChartPage.value);
}

function selectChartPage(page: ChartPage): void {
  activeChartPage.value = page;
}

function onChartTabKeydown(event: KeyboardEvent, page: ChartPage): void {
  const pages = orderedChartPages.value;
  const currentIndex = pages.indexOf(page);
  if (currentIndex < 0 || pages.length === 0) return;
  let nextIndex: number | null = null;
  if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % pages.length;
  if (event.key === "ArrowLeft")
    nextIndex = (currentIndex - 1 + pages.length) % pages.length;
  if (event.key === "Home") nextIndex = 0;
  if (event.key === "End") nextIndex = pages.length - 1;
  if (nextIndex === null) return;
  event.preventDefault();
  const tablist = (event.currentTarget as HTMLElement | null)?.closest(
    '[role="tablist"]',
  );
  const nextPage = pages[nextIndex]!;
  selectChartPage(nextPage);
  void nextTick(() => {
    tablist
      ?.querySelector<HTMLElement>(`[data-testid="gnc-chart-tab-${nextPage}"]`)
      ?.focus();
  });
}

function selectMissionReferenceChannel(
  channelId: MissionReferenceTrackingChannelId,
): void {
  if (!MISSION_REFERENCE_TABS.some((tab) => tab.id === channelId)) return;
  activeMissionReferenceChannelId.value = channelId;
}

function onMissionReferenceTabKeydown(
  event: KeyboardEvent,
  channelId: MissionReferenceTrackingChannelId,
): void {
  const currentIndex = MISSION_REFERENCE_TABS.findIndex(
    (tab) => tab.id === channelId,
  );
  if (currentIndex < 0) return;
  let nextIndex: number | null = null;
  if (event.key === "ArrowRight")
    nextIndex = (currentIndex + 1) % MISSION_REFERENCE_TABS.length;
  if (event.key === "ArrowLeft")
    nextIndex =
      (currentIndex - 1 + MISSION_REFERENCE_TABS.length) %
      MISSION_REFERENCE_TABS.length;
  if (event.key === "Home") nextIndex = 0;
  if (event.key === "End") nextIndex = MISSION_REFERENCE_TABS.length - 1;
  if (nextIndex === null) return;
  event.preventDefault();
  const nextTab = MISSION_REFERENCE_TABS[nextIndex]!;
  selectMissionReferenceChannel(nextTab.id);
  void nextTick(() => {
    panelRootEl.value
      ?.querySelector<HTMLElement>(
        `[data-testid="gnc-mission-reference-tab-${nextTab.id}"]`,
      )
      ?.focus();
  });
}

function focusLabel(): string {
  return t("gncLiveLab.chartFocusOpen");
}

function chartTitle(chartId: ChartId): string {
  const chart = CHART_DEFINITIONS.find((item) => item.id === chartId);
  return chart ? t(`gncLiveLab.${chart.titleKey}`) : "";
}

const momentInspectorSnapshot = computed(() =>
  linkedCursor.pinned.value
    ? buildMomentInspectorSnapshot(
        lab.currentTrajectory,
        lab.referenceTrajectory,
        linkedCursor.cursorTimeS.value,
      )
    : null,
);

const momentExplanation = computed(() =>
  linkedCursor.pinned.value
    ? deriveGncMomentExplanation(
        lab.currentTrajectory,
        linkedCursor.cursorTimeS.value,
        lab.currentRunSidecars,
      )
    : null,
);
const intervalAnalysis = computed<GncIntervalAnalysis | null>(() =>
  deriveGncIntervalAnalysis(
    lab.currentTrajectory,
    lab.referenceTrajectory,
    selectedRange.value,
    lab.currentRunSidecars ?? { gLoad: null, envelope: null },
  ),
);

const engineeringEventResult = computed(() =>
  deriveGncUnifiedEvents(lab.currentTrajectory, lab.referenceTrajectory, {
    currentRunIdentity: currentRunIdentity.value,
    referenceRunIdentity: referenceRunIdentity.value,
    limits: lab.currentRunSidecars,
  }),
);
const activeEngineeringEvent = computed(
  () =>
    engineeringEventResult.value.events.find(
      (event) => event.id === activeEngineeringEventId.value,
    ) ?? null,
);
// J-GNC-UI-04 acceptance gate — selecting *any* timestamp (scene slider, chart
// click) must move the event strip to the same sample, not only an explicit
// event click. When the cursor is pinned essentially AT an engineering moment
// (within a small tolerance) we highlight that moment; between moments nothing
// is claimed (honest — design principle §10). An explicit selection always
// wins so its exact identity is preserved.
const CURSOR_EVENT_MATCH_TOLERANCE_S = 0.25;
const cursorHighlightedEventId = computed<string | null>(() => {
  const explicit = activeEngineeringEventId.value;
  if (explicit !== null) return explicit;
  if (!linkedCursor.pinned.value) return null;
  const time = linkedCursor.cursorTimeS.value;
  if (time === null || !Number.isFinite(time)) return null;
  let bestId: string | null = null;
  let bestDelta = CURSOR_EVENT_MATCH_TOLERANCE_S;
  for (const event of engineeringEventResult.value.events) {
    if (!Number.isFinite(event.timeS)) continue;
    const delta = Math.abs(event.timeS - time);
    if (delta <= bestDelta) {
      bestDelta = delta;
      bestId = event.id;
    }
  }
  return bestId;
});
const engineeringTelemetryAvailable = computed<boolean>(() =>
  Boolean(
    lab.currentTrajectory?.samples.some((sample) => Number.isFinite(sample.t)),
  ),
);
const canvasAnalysisDockVisible = computed<boolean>(
  () => isCanvasChrome.value && engineeringTelemetryAvailable.value,
);
const causalDiagnosisFindings = computed<readonly SubsystemNodeHealthLite[]>(
  () =>
    lab.currentTrajectory?.meta?.subsystemHealth?.nodes.filter(
      (node) => node.status !== "ok" && node.status !== "unavailable",
    ) ?? [],
);
const effectiveAnalysisWidthPx = computed<number>(() => {
  const measured = analysisLayoutWidthPx.value;
  const viewport = analysisViewportWidthPx.value;
  if (measured > 0 && viewport > 0) return Math.min(measured, viewport);
  return measured > 0 ? measured : viewport;
});
const analysisDrawerDesktop = computed<boolean>(
  () => effectiveAnalysisWidthPx.value >= ANALYSIS_DRAWER_DESKTOP_MIN_PX,
);
const analysisDrawerCanPin = computed<boolean>(
  () => effectiveAnalysisWidthPx.value >= ANALYSIS_DRAWER_PIN_MIN_PX,
);
const analysisDrawerRtl = computed<boolean>(() => locale.value === "ar");
const analysisDrawerMaxWidthPx = computed<number>(() =>
  Math.max(
    ANALYSIS_DRAWER_MIN_WIDTH_PX,
    Math.min(
      ANALYSIS_DRAWER_MAX_WIDTH_PX,
      Math.floor(effectiveAnalysisWidthPx.value * 0.46),
    ),
  ),
);
const analysisDrawerLayoutMode = computed<string>(() => {
  if (showPanelChrome.value) return "document-flow";
  if (!analysisDrawerDesktop.value) return "bounded-bottom-sheet";
  if (analysisDrawerPinned.value) return "pinned";
  return analysisDrawerOpen.value ? "overlay" : "closed";
});
const analysisDrawerFindingTone = computed<"clear" | "warning" | "danger">(
  () => {
    if (
      causalDiagnosisFindings.value.some((node) => node.status === "failed")
    ) {
      return "danger";
    }
    return causalDiagnosisFindings.value.length > 0 ? "warning" : "clear";
  },
);
const analysisDrawerTriggerClass = computed<string>(() => {
  if (analysisDrawerFindingTone.value === "danger") {
    return "border-danger/55 bg-danger/[0.08] text-danger hover:bg-danger/[0.13]";
  }
  if (analysisDrawerFindingTone.value === "warning") {
    return "border-warning/55 bg-warning/[0.07] text-warning hover:bg-warning/[0.12]";
  }
  return analysisDrawerOpen.value
    ? "border-accent/55 bg-accent/[0.08] text-accent"
    : "border-line/65 bg-graphite-deeper/75 text-text-secondary hover:border-accent/45 hover:text-accent";
});
const analysisDrawerGridStyle = computed<Record<string, string> | undefined>(
  () =>
    analysisDrawerDesktop.value && analysisDrawerPinned.value
      ? {
          gridTemplateColumns: `minmax(0, 1fr) ${analysisDrawerWidthPx.value}px`,
        }
      : undefined,
);
const analysisDrawerStyle = computed<Record<string, string> | undefined>(() => {
  if (!analysisDrawerDesktop.value) return undefined;
  if (analysisDrawerPinned.value) {
    const style: Record<string, string> = {
      width: "100%",
      maxWidth: "none",
      direction: analysisDrawerRtl.value ? "rtl" : "ltr",
    };
    return style;
  }
  const style: Record<string, string> = {
    width: `${analysisDrawerWidthPx.value}px`,
    maxWidth: "calc(100% - 1rem)",
    insetInlineEnd: "0",
    insetInlineStart: "auto",
    direction: analysisDrawerRtl.value ? "rtl" : "ltr",
  };
  return style;
});

function clampAnalysisDrawerWidth(widthPx: number): number {
  return Math.min(
    analysisDrawerMaxWidthPx.value,
    Math.max(ANALYSIS_DRAWER_MIN_WIDTH_PX, Math.round(widthPx)),
  );
}

function scheduleAnalysisPlotResizes(): void {
  void nextTick(() => {
    for (const chart of CHART_DEFINITIONS) {
      if (chartDefinitionVisible(chart)) queueLifecycleResize(chart.host.value);
    }
    if (focusPlotEl.value) queueLifecycleResize(focusPlotEl.value);
  });
}

function setAnalysisDrawerWidth(widthPx: number): void {
  const nextWidth = clampAnalysisDrawerWidth(widthPx);
  if (nextWidth === analysisDrawerWidthPx.value) return;
  analysisDrawerWidthPx.value = nextWidth;
  scheduleAnalysisPlotResizes();
}

function openAnalysisDrawer(explicit = true): void {
  if (alertsInspectorOpen.value) void closeAlertsInspector(false);
  if (!analysisDrawerDesktop.value) {
    mobileAnalysisExpanded.value = true;
    return;
  }
  analysisDrawerOpen.value = true;
  if (explicit) analysisDrawerAutoOpened.value = false;
}

async function closeAnalysisDrawer(returnFocus = true): Promise<void> {
  analysisDrawerOpen.value = false;
  analysisDrawerPinned.value = false;
  analysisDrawerAutoOpened.value = false;
  mobileAnalysisExpanded.value = false;
  scheduleAnalysisPlotResizes();
  await nextTick();
  if (returnFocus) analysisDrawerTriggerEl.value?.focus();
}

function toggleAnalysisDrawer(): void {
  if (!analysisDrawerDesktop.value) {
    if (mobileAnalysisExpanded.value) {
      void closeAnalysisDrawer();
    } else {
      openAnalysisDrawer();
    }
    return;
  }
  if (analysisDrawerOpen.value) {
    void closeAnalysisDrawer();
  } else {
    openAnalysisDrawer();
  }
}

function toggleAnalysisDrawerPin(): void {
  if (analysisDrawerPinned.value) {
    analysisDrawerPinned.value = false;
  } else {
    if (!analysisDrawerCanPin.value) return;
    analysisDrawerOpen.value = true;
    analysisDrawerPinned.value = true;
  }
  analysisDrawerAutoOpened.value = false;
  scheduleAnalysisPlotResizes();
}

function analysisLayoutIsRtl(): boolean {
  if (analysisDrawerRtl.value) return true;
  const layout = chartAnalysisLayoutEl.value;
  if (
    layout?.closest('[dir="rtl"]') ||
    (typeof document !== "undefined" && document.documentElement.dir === "rtl")
  ) {
    return true;
  }
  if (layout && typeof window !== "undefined") {
    return window.getComputedStyle(layout).direction === "rtl";
  }
  return false;
}

function onAnalysisResizePointerDown(event: PointerEvent): void {
  if (!analysisDrawerPinned.value && !analysisDrawerOpen.value) return;
  if (event.button !== 0) return;
  event.preventDefault();
  analysisDrawerAutoOpened.value = false;
  analysisResizeActive = true;
  analysisResizeStartClientX = event.clientX;
  analysisResizeStartWidthPx = analysisDrawerWidthPx.value;
  const target = event.currentTarget as HTMLElement;
  target.setPointerCapture?.(event.pointerId);
}

function onAnalysisResizePointerMove(event: PointerEvent): void {
  if (!analysisResizeActive) return;
  const physicalDelta = event.clientX - analysisResizeStartClientX;
  const inlineDelta = analysisLayoutIsRtl() ? physicalDelta : -physicalDelta;
  setAnalysisDrawerWidth(analysisResizeStartWidthPx + inlineDelta);
}

function onAnalysisResizePointerEnd(event: PointerEvent): void {
  if (!analysisResizeActive) return;
  analysisResizeActive = false;
  const target = event.currentTarget as HTMLElement;
  if (target.hasPointerCapture?.(event.pointerId)) {
    target.releasePointerCapture?.(event.pointerId);
  }
}

function onAnalysisResizeKeydown(event: KeyboardEvent): void {
  let nextWidth: number | null = null;
  if (event.key === "Home") nextWidth = ANALYSIS_DRAWER_MIN_WIDTH_PX;
  if (event.key === "End") nextWidth = analysisDrawerMaxWidthPx.value;
  if (event.key === "ArrowRight") {
    nextWidth =
      analysisDrawerWidthPx.value +
      (analysisLayoutIsRtl()
        ? ANALYSIS_DRAWER_KEYBOARD_STEP_PX
        : -ANALYSIS_DRAWER_KEYBOARD_STEP_PX);
  }
  if (event.key === "ArrowLeft") {
    nextWidth =
      analysisDrawerWidthPx.value +
      (analysisLayoutIsRtl()
        ? -ANALYSIS_DRAWER_KEYBOARD_STEP_PX
        : ANALYSIS_DRAWER_KEYBOARD_STEP_PX);
  }
  if (nextWidth === null) return;
  event.preventDefault();
  analysisDrawerAutoOpened.value = false;
  setAnalysisDrawerWidth(nextWidth);
}

function measureAnalysisLayout(): void {
  analysisViewportWidthPx.value = window.innerWidth;
  const measuredWidth =
    chartAnalysisLayoutEl.value?.getBoundingClientRect().width;
  analysisLayoutWidthPx.value =
    measuredWidth && measuredWidth > 0 ? measuredWidth : window.innerWidth;
}

watch(
  () => [props.activeWorkMode, analysisDrawerDesktop.value] as const,
  ([mode, desktop], previous) => {
    const previousMode = previous?.[0];
    if (!desktop) return;
    if (mode === "diagnose") {
      if (alertsInspectorOpen.value) void closeAlertsInspector(false);
      if (!analysisDrawerOpen.value) {
        analysisDrawerOpen.value = true;
        analysisDrawerAutoOpened.value = true;
      }
      return;
    }
    if (
      previousMode === "diagnose" &&
      analysisDrawerAutoOpened.value &&
      !analysisDrawerPinned.value
    ) {
      void closeAnalysisDrawer(false);
    }
  },
  { immediate: true },
);

watch(analysisDrawerCanPin, (canPin) => {
  if (canPin || !analysisDrawerPinned.value) return;
  analysisDrawerPinned.value = false;
  analysisDrawerOpen.value = true;
  scheduleAnalysisPlotResizes();
});

watch(analysisDrawerMaxWidthPx, () => {
  setAnalysisDrawerWidth(analysisDrawerWidthPx.value);
});

// J-GNC-UI-05 §5.9 — the causal-diagnosis rail states onsets in SECONDS. Those
// instants are drawn on every `t (s)` chart (vertical severity-coloured rule +
// label) and projected onto the range/altitude trajectory, whose x-axis is
// distance. Without this the rail's "onset t=4.701 s" was unreachable prose:
// no plot carried a mark at the stated time, so the screen's own question
// ("which subsystem owns the first actionable cause?") could not be answered
// from the charts (Rule #10 consumer reach, Rule #94 decision support).
const diagnosisTimeMarkers = computed<readonly GncDiagnosisTimeMarker[]>(() =>
  deriveDiagnosisTimeMarkers(
    lab.currentTrajectory?.meta?.subsystemHealth ?? null,
  ),
);

/**
 * Redraw key for the marker overlay. Charts are re-drawn when the SET of
 * onsets changes — not on every cursor move (the cursor has its own cheap
 * shape/trace path in `syncCursorOnHost`).
 */
const diagnosisMarkerKey = computed<string>(() =>
  diagnosisTimeMarkers.value
    .map((marker) => `${marker.subsystem}@${marker.timeS}:${marker.status}`)
    .join("|"),
);

/**
 * Shape-name prefix so `syncCursorOnHost` can tell an onset rule from the
 * cursor rule it rebuilds on every hover. Onset shapes are preserved across
 * cursor relayouts; only the cursor + range shapes are recycled.
 */
const DIAGNOSIS_ONSET_SHAPE_PREFIX = "__gnc_diagnosis_onset__";

function diagnosisSubsystemLabel(marker: GncDiagnosisTimeMarker): string {
  return t(`gncLiveLab.subsystemHealth.subsystem.${marker.subsystem}`);
}

/** `navigation 4.701` — subsystem + instant, in the chart's own axis units. */
function diagnosisOnsetAnnotationText(marker: GncDiagnosisTimeMarker): string {
  return ` ${diagnosisSubsystemLabel(marker)} ${marker.timeS.toFixed(3)}`;
}

// Clicking an onset places the shared cursor WITHOUT navigating: every chart,
// the moment inspector and the navigation-uncertainty ellipses jump to that
// instant in place, so the operator can walk cause → effect and watch the
// whole screen agree on one time (Rule #73 display atomicity).
function pinDiagnosisOnset(payload: {
  timeS: number;
  node: SubsystemNodeHealthLite;
}): void {
  if (!Number.isFinite(payload.timeS)) return;
  linkedCursor.pin(payload.timeS, "causal-diagnosis", {
    eventId: payload.node.linked_event_id ?? null,
  });
}

const causalDiagnosisDrawerSummary = computed<string>(() => {
  const first = causalDiagnosisFindings.value[0];
  if (!first) return t("gncLiveLab.subsystemHealth.drawerClear");
  const count = causalDiagnosisFindings.value.length;
  return t(
    pluralKey("gncLiveLab.subsystemHealth.drawerSummary", locale.value, count),
    {
      count,
      subsystem: t(`gncLiveLab.subsystemHealth.subsystem.${first.subsystem}`),
    },
  );
});

async function selectEngineeringEvent(
  event: GncEngineeringEvent,
): Promise<void> {
  displayMode.value = "charts";
  selectChartPage(event.chartPage);
  linkedCursor.pin(event.timeS, "event-strip", { eventId: event.id });
  await nextTick();
  await openChartFocus(event.chartId);
  // The bounded mobile dock keeps charts visible first. Reveal the inspector
  // inside that dock after pinning so the action has immediate, visible
  // confirmation without opening a sheet or consuming chart height.
  revealDockInspector();
}

function normalizeRangeSelection(
  startS: number,
  endS: number,
): GncIntervalRange {
  return { startS: Math.min(startS, endS), endS: Math.max(startS, endS) };
}

function clearRangeAnalysis(): void {
  pendingRangeStartS.value = null;
  selectedRange.value = null;
  rangeAnalysisArmed.value = false;
  activeIntervalDockTab.value = "summary";
  scheduleCursorVisualUpdate();
}

function toggleRangeAnalysis(): void {
  rangeAnalysisArmed.value = !rangeAnalysisArmed.value;
  if (!rangeAnalysisArmed.value) pendingRangeStartS.value = null;
}

function setRangeEndpoint(timeS: number): void {
  if (!Number.isFinite(timeS)) return;
  if (pendingRangeStartS.value === null) {
    pendingRangeStartS.value = timeS;
    selectedRange.value = null;
    return;
  }
  selectedRange.value = normalizeRangeSelection(
    pendingRangeStartS.value,
    timeS,
  );
  pendingRangeStartS.value = null;
  rangeAnalysisArmed.value = false;
  activeIntervalDockTab.value = "summary";
  scheduleCursorVisualUpdate();
  void nextTick(revealDockInspector);
}

function selectIntervalDockTab(tab: IntervalDockTab): void {
  activeIntervalDockTab.value = tab;
}

function usePinnedMomentForRangeEndpoint(): void {
  const timeS = linkedCursor.cursorTimeS.value;
  if (timeS === null) return;
  setRangeEndpoint(timeS);
}

function pinRangeTime(
  timeS: number,
  chartId: ChartId = "range-altitude",
): void {
  linkedCursor.pin(timeS, chartId);
  selectChartPage(
    CHART_DEFINITIONS.find((chart) => chart.id === chartId)?.page ?? "overview",
  );
}

function evidenceChartForLimit(limit: GncIntervalLimitSummary): ChartId {
  return limit.key === "dynamicPressure" ? "environment" : "accel";
}

function isConfiguredIntervalLimit(
  limit: GncIntervalLimitSummary,
): limit is Extract<GncIntervalLimitSummary, { kind: "configured" }> {
  return limit.kind === "configured";
}

async function showIntervalLimitEvidence(
  limit: GncIntervalLimitSummary,
): Promise<void> {
  if (!isConfiguredIntervalLimit(limit) || limit.peakTimeS === null) return;
  const chartId = evidenceChartForLimit(limit);
  const chart = CHART_DEFINITIONS.find((item) => item.id === chartId);
  if (!chart) return;
  selectChartPage(chart.page);
  pinRangeTime(limit.peakTimeS, chartId);
  await nextTick();
  panelRootEl.value
    ?.querySelector<HTMLElement>(`[data-chart-card="${chartId}"]`)
    ?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
}

function formatIntervalValue(value: number | null, decimals: number): string {
  return value === null || !Number.isFinite(value)
    ? "—"
    : value.toFixed(decimals);
}

function formatIntervalSigned(value: number | null, decimals: number): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const text = value.toFixed(decimals);
  const numeric = Number(text);
  return numeric > 0 ? `+${text}` : text;
}

function intervalLimitText(limit: GncIntervalLimitSummary): string {
  if (limit.kind === "missing") {
    return t("gncLiveLab.intervalAnalysis.limitMissing");
  }
  if (limit.kind === "disabled") {
    return t("gncLiveLab.intervalAnalysis.limitDisabled");
  }
  if (!isConfiguredIntervalLimit(limit)) return "—";
  if (limit.exceedanceSampleCount === 0) {
    return t("gncLiveLab.intervalAnalysis.limitClear", {
      limit: limit.configuredValue.toFixed(limit.decimals),
      unit: limit.unit,
    });
  }
  return t("gncLiveLab.intervalAnalysis.limitExceeded", {
    count: limit.exceedanceSampleCount,
    peak: formatIntervalValue(limit.peakValue, limit.decimals),
    time:
      limit.peakTimeS === null || !Number.isFinite(limit.peakTimeS)
        ? "—"
        : limit.peakTimeS.toFixed(3),
    margin: formatIntervalSigned(limit.peakMargin, limit.decimals),
    unit: limit.unit,
  });
}

function metricStatText(summary: GncIntervalMetricSummary): string {
  return t("gncLiveLab.intervalAnalysis.metricStats", {
    min: formatIntervalValue(summary.min, summary.decimals),
    max: formatIntervalValue(summary.max, summary.decimals),
    mean: formatIntervalValue(summary.mean, summary.decimals),
    delta: formatIntervalSigned(summary.delta, summary.decimals),
    rate: formatIntervalSigned(summary.ratePerS, summary.decimals),
    unit: summary.unit,
  });
}

function isSelectedEvidence(chartId: ChartId): boolean {
  return (
    cursorPinned.value &&
    (linkedCursor.sourceChartId.value === chartId ||
      activeEngineeringEvent.value?.chartId === chartId)
  );
}

function revealDockInspector(): void {
  if (alertsInspectorOpen.value) void closeAlertsInspector(false);
  if (analysisDrawerDesktop.value) {
    analysisDrawerOpen.value = true;
  } else {
    mobileAnalysisExpanded.value = true;
  }
  void nextTick(() => {
    const inspector = analysisDockScrollEl.value?.querySelector<HTMLElement>(
      "[data-testid='gnc-moment-inspector']",
    );
    inspector?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  });
}

async function showMomentEvidence(
  chartId: GncMomentEvidenceChartId,
): Promise<void> {
  const chart = CHART_DEFINITIONS.find((item) => item.id === chartId);
  if (!chart) return;
  if (focusedChartDefinition.value) await closeChartFocus();
  selectChartPage(chart.page);
  const pinnedTimeS = linkedCursor.cursorTimeS.value;
  if (linkedCursor.pinned.value && pinnedTimeS !== null) {
    linkedCursor.pin(pinnedTimeS, chart.id);
  }
  await nextTick();
  const focusButton = panelRootEl.value?.querySelector<HTMLButtonElement>(
    `[data-testid="gnc-chart-focus-${chart.id}"]`,
  );
  focusButton?.focus({ preventScroll: true });
  focusButton?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
}

// J-GNC-UI-05 §5.9 — open a subsystem-health node's linked evidence chart.
// The node ids are GncChartId values; navigate to the chart's page in Charts
// mode and focus it (plan §5.8 verdict→evidence→subsystem path).
async function showSubsystemEvidence(
  node: SubsystemNodeHealthLite,
): Promise<void> {
  const chart = CHART_DEFINITIONS.find(
    (item) => item.id === node.linked_chart_id,
  );
  if (!chart) return;
  if (
    node.sample_time_s !== null &&
    node.sample_time_s !== undefined &&
    Number.isFinite(node.sample_time_s)
  ) {
    linkedCursor.pin(node.sample_time_s, chart.id);
  }
  displayMode.value = "charts";
  selectChartPage(chart.page);
  await nextTick();
  await openChartFocus(chart.id);
}

// J-GNC-UI-05 §5.8 — clicking an alert with a timestamp pins the linked cursor
// to that time so all consumers (scene, HUD, charts, moment inspector) jump to
// the evidence instant (acceptance #3: verdict→evidence in 2 clicks).
function onAlertActivate(
  alert: import("@/lib/gncAlertHierarchy").GncAlert,
): void {
  if (alert.timeS !== null && Number.isFinite(alert.timeS)) {
    linkedCursor.pin(alert.timeS, "alert-hierarchy");
  }
}

// J-GNC-UI-05 §5.12 — severity-ordered operator alert hierarchy re-presenting
// already-published run evidence (warnings + envelope + g-load + reliability).
// Every alert carries value/limit/source so it is explainable (Rule #36).
const operatorAlerts = computed(() =>
  deriveGncAlertHierarchy({
    warnings: runWarnings.value,
    envelope: lab.currentRunSidecars?.envelope ?? null,
    gLoad: lab.currentRunSidecars?.gLoad ?? null,
    reliable: lab.currentTrajectory?.meta?.reliable !== false,
    unreliableReason: lab.currentTrajectory?.meta?.unreliableReason ?? null,
  }),
);

/**
 * Canvas alert disclosure is deliberately independent from the alert
 * derivation above. The first row is already the authoritative highest
 * severity because `deriveGncAlertHierarchy` owns the stable rank ordering;
 * this layer only re-presents that truth in the operational rail.
 */
const highestOperatorAlert = computed(() => operatorAlerts.value[0] ?? null);
const highestAlertSeverity = computed<GncAlertSeverity | null>(
  () => highestOperatorAlert.value?.severity ?? null,
);
const highestAlertSeverityLabel = computed<string>(() =>
  highestAlertSeverity.value
    ? t(`gncLiveLab.alertHierarchy.severity.${highestAlertSeverity.value}`)
    : "",
);
const alertsInspectorDesktop = computed<boolean>(
  () => effectiveAnalysisWidthPx.value >= ANALYSIS_DRAWER_DESKTOP_MIN_PX,
);
const alertsInspectorMaxWidthPx = computed<number>(() =>
  Math.max(
    ALERTS_INSPECTOR_MIN_WIDTH_PX,
    Math.min(
      ALERTS_INSPECTOR_MAX_WIDTH_PX,
      Math.floor(effectiveAnalysisWidthPx.value * 0.46),
    ),
  ),
);
const alertsInspectorLayoutMode = computed<string>(() =>
  alertsInspectorDesktop.value ? "overlay" : "bounded-bottom-sheet",
);
const alertSummaryToneClass = computed<string>(() => {
  switch (highestAlertSeverity.value) {
    case "failure":
      return "border-danger/55 bg-danger/[0.08] text-danger hover:bg-danger/[0.13]";
    case "violation":
      return "border-orange-400/55 bg-orange-400/[0.08] text-orange-300 hover:bg-orange-400/[0.13]";
    case "warning":
      return "border-amber-400/55 bg-amber-400/[0.08] text-amber-300 hover:bg-amber-400/[0.13]";
    case "advisory":
      return "border-accent/55 bg-accent/[0.08] text-accent hover:bg-accent/[0.13]";
    case "info":
      return "border-line/65 bg-graphite-deeper/75 text-text-secondary hover:border-accent/45 hover:text-accent";
    default:
      return alertsInspectorOpen.value
        ? "border-accent/55 bg-accent/[0.08] text-accent"
        : "border-line/65 bg-graphite-deeper/75 text-text-secondary hover:border-accent/45 hover:text-accent";
  }
});
const alertsTriggerAccessibleSummary = computed<string>(() => {
  const first = highestOperatorAlert.value;
  if (!first) return t("gncLiveLab.alertHierarchy.noAlertsSummary");
  return t("gncLiveLab.alertHierarchy.triggerSummary", {
    count: operatorAlerts.value.length,
    severity: highestAlertSeverityLabel.value,
    message: first.message,
  });
});
const alertsInspectorHeaderSummary = computed<string>(() => {
  if (!highestOperatorAlert.value) {
    return t("gncLiveLab.alertHierarchy.noAlertsSummary");
  }
  return t(
    operatorAlerts.value.length === 1
      ? "gncLiveLab.alertHierarchy.inspectorSummaryOne"
      : "gncLiveLab.alertHierarchy.inspectorSummaryMany",
    {
      count: operatorAlerts.value.length,
      severity: highestAlertSeverityLabel.value,
    },
  );
});
const alertsInspectorStyle = computed<Record<string, string> | undefined>(
  () => {
    if (!alertsInspectorDesktop.value) return undefined;
    return {
      width: `${alertsInspectorWidthPx.value}px`,
      maxWidth: "calc(100% - 1rem)",
      left: analysisDrawerRtl.value ? "0" : "auto",
      right: analysisDrawerRtl.value ? "auto" : "0",
      direction: analysisDrawerRtl.value ? "rtl" : "ltr",
    };
  },
);

function clampAlertsInspectorWidth(widthPx: number): number {
  return Math.min(
    alertsInspectorMaxWidthPx.value,
    Math.max(ALERTS_INSPECTOR_MIN_WIDTH_PX, Math.round(widthPx)),
  );
}

function setAlertsInspectorWidth(widthPx: number): void {
  alertsInspectorWidthPx.value = clampAlertsInspectorWidth(widthPx);
}

async function openAlertsInspector(): Promise<void> {
  if (!isCanvasChrome.value || !lab.currentTrajectory) return;
  if (
    analysisDrawerOpen.value ||
    analysisDrawerPinned.value ||
    mobileAnalysisExpanded.value
  ) {
    await closeAnalysisDrawer(false);
  }
  alertsInspectorOpen.value = true;
}

async function closeAlertsInspector(returnFocus = true): Promise<void> {
  alertsInspectorOpen.value = false;
  alertsResizeActive = false;
  await nextTick();
  if (returnFocus) alertsInspectorTriggerEl.value?.focus();
}

function toggleAlertsInspector(): void {
  if (alertsInspectorOpen.value) {
    void closeAlertsInspector();
  } else {
    void openAlertsInspector();
  }
}

function onAlertsResizePointerDown(event: PointerEvent): void {
  if (!alertsInspectorOpen.value || !alertsInspectorDesktop.value) return;
  if (event.button !== 0) return;
  event.preventDefault();
  alertsResizeActive = true;
  alertsResizeStartClientX = event.clientX;
  alertsResizeStartWidthPx = alertsInspectorWidthPx.value;
  const target = event.currentTarget as HTMLElement;
  target.setPointerCapture?.(event.pointerId);
}

function onAlertsResizePointerMove(event: PointerEvent): void {
  if (!alertsResizeActive) return;
  const physicalDelta = event.clientX - alertsResizeStartClientX;
  const inlineDelta = analysisLayoutIsRtl() ? physicalDelta : -physicalDelta;
  setAlertsInspectorWidth(alertsResizeStartWidthPx + inlineDelta);
}

function onAlertsResizePointerEnd(event: PointerEvent): void {
  if (!alertsResizeActive) return;
  alertsResizeActive = false;
  const target = event.currentTarget as HTMLElement;
  if (target.hasPointerCapture?.(event.pointerId)) {
    target.releasePointerCapture?.(event.pointerId);
  }
}

function onAlertsResizeKeydown(event: KeyboardEvent): void {
  let nextWidth: number | null = null;
  if (event.key === "Home") nextWidth = ALERTS_INSPECTOR_MIN_WIDTH_PX;
  if (event.key === "End") nextWidth = alertsInspectorMaxWidthPx.value;
  if (event.key === "ArrowRight") {
    nextWidth =
      alertsInspectorWidthPx.value +
      (analysisLayoutIsRtl()
        ? ALERTS_INSPECTOR_KEYBOARD_STEP_PX
        : -ALERTS_INSPECTOR_KEYBOARD_STEP_PX);
  }
  if (event.key === "ArrowLeft") {
    nextWidth =
      alertsInspectorWidthPx.value +
      (analysisLayoutIsRtl()
        ? -ALERTS_INSPECTOR_KEYBOARD_STEP_PX
        : ALERTS_INSPECTOR_KEYBOARD_STEP_PX);
  }
  if (nextWidth === null) return;
  event.preventDefault();
  setAlertsInspectorWidth(nextWidth);
}

watch(alertsInspectorMaxWidthPx, () => {
  setAlertsInspectorWidth(alertsInspectorWidthPx.value);
});

watch(
  () => [isCanvasChrome.value, lab.currentTrajectory] as const,
  ([canvas, trajectory]) => {
    if ((!canvas || !trajectory) && alertsInspectorOpen.value) {
      void closeAlertsInspector(false);
    }
  },
);

// J-GNC-UI-05 §5.10 — readiness sequence (pre-run gates) derived from
// authoritative store states. No backend needed — each condition reads the
// same store signals that govern actual run dispatch (Rule #3). The raw
// serverStates are forwarded so an in-flight sync resolves to `pending` and an
// offline server to `unavailable` instead of a false `fail` (§5.10).
const readinessGates = computed(() =>
  deriveReadinessSequence({
    vehicleServerState: vehicleStore.serverState,
    missionServerState: missionStore.serverState,
    simSettingsConfirmed: lab.simSettingsConfirmed,
    missionReferenceRequired: true,
    missionReferenceAvailable: lab.missionReference !== null,
    missionReferenceLoading: lab.missionReferenceLoading,
    missionReferenceError: lab.missionReferenceError?.message ?? null,
    runSourceServerState: gnc.serverState,
    referenceSourceFresh: !lab.referenceStale && !lab.referenceFrozenDiverged,
    referenceStaleReason: lab.referenceStale
      ? "Reference baseline diverged from the active draft."
      : lab.referenceFrozenDiverged
        ? "Frozen reference no longer matches the current draft."
        : null,
    gncValidationClear: gnc.readinessGaps.length === 0,
    gncGaps: gnc.readinessGaps,
  }),
);

const cursorSourceTitle = computed<string>(() => {
  const id = linkedCursor.sourceChartId.value;
  return id ? chartTitle(id as ChartId) : "—";
});

async function resizePlotHost(host: HTMLDivElement | null): Promise<void> {
  if (!plotly || !host) return;
  const plots = plotly.Plots as unknown as {
    resize?: (element: HTMLDivElement) => void | Promise<void>;
  };
  await plots?.resize?.(host);
}

function renderedChartHasData(chart: ChartDefinition): boolean {
  const host = chart.host
    .value as unknown as PlotlyTypes.PlotlyHTMLElement | null;
  return Boolean(
    host?.data?.some(
      (trace) =>
        !isLinkedCursorTrace(trace) &&
        (trace as { type?: unknown }).type !== "scatter3d",
    ),
  );
}

function focusAxisRef(index: number, axis: "x" | "y"): string {
  return index === 0 ? axis : `${axis}${index + 1}`;
}

function focusLayoutAxisKey(index: number, axis: "x" | "y"): string {
  return index === 0 ? `${axis}axis` : `${axis}axis${index + 1}`;
}

function focusDomains(count: number): Array<[number, number]> {
  if (count <= 1) return [[0, 1]];
  const gap = 0.055;
  const rawWeights =
    count === 2
      ? [0.58, 0.42]
      : [0.46, ...Array.from({ length: count - 1 }, () => 0.54 / (count - 1))];
  const available = 1 - gap * (count - 1);
  const total = rawWeights.reduce((sum, value) => sum + value, 0);
  let top = 1;
  return rawWeights.map((weight) => {
    const height = (weight / total) * available;
    const bottom = Math.max(0, top - height);
    const domain: [number, number] = [bottom, top];
    top = bottom - gap;
    return domain;
  });
}

function focusAxisTitle(axis: unknown): string {
  if (typeof axis !== "object" || axis === null) return "";
  const title = (axis as { title?: unknown }).title;
  if (typeof title === "string") return title;
  if (typeof title === "object" && title !== null) {
    const text = (title as { text?: unknown }).text;
    return typeof text === "string" ? text : "";
  }
  return "";
}

function composeFocusedSubplotFigure(
  charts: ReadonlyArray<ChartDefinition>,
  target: HTMLDivElement,
): { data: PlotlyTypes.Data[]; layout: Partial<PlotlyTypes.Layout> } {
  const domains = focusDomains(charts.length);
  const data: PlotlyTypes.Data[] = [];
  const firstHost = charts[0]?.host.value as unknown as
    | PlotlyTypes.PlotlyHTMLElement
    | undefined;
  const firstLayout = (firstHost?.layout ?? {}) as Record<string, unknown>;
  const surface = plotSurfaceLayout();
  const layout = {
    paper_bgcolor: firstLayout.paper_bgcolor ?? surface.paper_bgcolor,
    plot_bgcolor: firstLayout.plot_bgcolor ?? surface.plot_bgcolor,
    autosize: true,
    margin: isCanvasChrome.value
      ? { t: 26, r: 12, b: 28, l: 48 }
      : { t: 32, r: 18, b: 40, l: 58 },
    showlegend: false,
    hovermode: "closest",
    height: hostPlotHeight(target, 560, 320),
    dragmode: focusTool.value,
    annotations: [] as unknown[],
  } as Record<string, unknown>;

  charts.forEach((chart, index) => {
    const host = chart.host.value as unknown as PlotlyTypes.PlotlyHTMLElement;
    const sourceLayout = (host.layout ?? {}) as unknown as Record<
      string,
      unknown
    >;
    const xAxisKey = focusLayoutAxisKey(index, "x");
    const yAxisKey = focusLayoutAxisKey(index, "y");
    const xRef = focusAxisRef(index, "x");
    const yRef = focusAxisRef(index, "y");
    const sourceXAxis = (sourceLayout.xaxis ?? {}) as Record<string, unknown>;
    const sourceYAxis = (sourceLayout.yaxis ?? {}) as Record<string, unknown>;
    layout[xAxisKey] = {
      ...sourceXAxis,
      domain: [0, 1],
      anchor: yRef,
      automargin: true,
    };
    layout[yAxisKey] = {
      ...sourceYAxis,
      domain: domains[index],
      anchor: xRef,
      automargin: true,
    };
    const title = t(`gncLiveLab.${chart.titleKey}`);
    (layout.annotations as unknown[]).push({
      text: title,
      x: 0,
      y: domains[index]![1],
      xref: "paper",
      yref: "paper",
      xanchor: "left",
      yanchor: "bottom",
      showarrow: false,
      font: { color: PALETTE.text, size: 11 },
      bgcolor: "rgba(6, 7, 8, 0.72)",
      bordercolor: "rgba(79, 184, 214, 0.28)",
      borderpad: 3,
    });
    for (const trace of host.data ?? []) {
      if (
        isLinkedCursorTrace(trace) ||
        (trace as { type?: unknown }).type === "scatter3d"
      ) {
        continue;
      }
      data.push({
        ...(trace as unknown as Record<string, unknown>),
        xaxis: xRef,
        yaxis: yRef,
      } as unknown as PlotlyTypes.Data);
    }

    const xTitle = focusAxisTitle(sourceXAxis);
    const yTitle = focusAxisTitle(sourceYAxis);
    if (xTitle) {
      (layout[xAxisKey] as Record<string, unknown>).title = {
        text: xTitle,
        font: baseAxis.titlefont,
      };
    }
    if (yTitle) {
      (layout[yAxisKey] as Record<string, unknown>).title = {
        text: yTitle,
        font: baseAxis.titlefont,
      };
    }
  });

  return {
    data,
    layout: layout as Partial<PlotlyTypes.Layout>,
  };
}

function focusedChartRenderIsCurrent(
  revision: number,
  chartId: ChartId,
  target: HTMLDivElement,
): boolean {
  const chart = CHART_DEFINITIONS.find((item) => item.id === chartId);
  return (
    revision === focusedChartRenderRevision &&
    displayMode.value === "charts" &&
    focusedChartId.value === chartId &&
    focusPlotEl.value === target &&
    target.isConnected &&
    chart !== undefined &&
    chartDefinitionVisible(chart)
  );
}

function renderFocusedChart(): Promise<void> {
  const revision = ++focusedChartRenderRevision;
  const chartId = focusedChartId.value;
  const target = focusPlotEl.value;
  const queuedRender = focusedChartRenderTail.then(async () => {
    if (!chartId || !target) return;
    const chart = CHART_DEFINITIONS.find((item) => item.id === chartId);
    const source = chart?.host.value;
    if (
      !chart ||
      !source ||
      !focusedChartRenderIsCurrent(revision, chartId, target)
    ) {
      if (
        livePlotHosts.has(target) ||
        (target as unknown as PlotlyTypes.PlotlyHTMLElement).data
      ) {
        purgePlotHost(target);
      }
      return;
    }

    const P = await ensurePlotly();
    if (!focusedChartRenderIsCurrent(revision, chartId, target)) {
      purgePlotHost(target);
      return;
    }
    const renderedSource = source as unknown as PlotlyTypes.PlotlyHTMLElement;
    const sourceData = (renderedSource.data ?? []).filter(
      (trace) => !isLinkedCursorTrace(trace),
    );
    const sourceLayout = renderedSource.layout ?? {};
    if (!chart.is3d && focusedLayerCharts.value.length > 0) {
      const composed = composeFocusedSubplotFigure(
        [chart, ...focusedLayerCharts.value].filter(renderedChartHasData),
        target,
      );
      await P.react(target, composed.data, composed.layout, {
        responsive: true,
        displayModeBar: false,
      });
    } else {
      await P.react(
        target,
        sourceData,
        {
          ...sourceLayout,
          autosize: true,
          height: hostPlotHeight(target, 560, 320),
          dragmode: focusTool.value,
        },
        { responsive: true, displayModeBar: false },
      );
    }
    if (!focusedChartRenderIsCurrent(revision, chartId, target)) {
      purgePlotHost(target);
      return;
    }
    markPlotHostLive(target);
    bindChartCursorEvents(chart, target);
    scheduleCursorVisualUpdate();
    queueLifecycleResize(target);
  });
  focusedChartRenderTail = queuedRender.catch(() => undefined);
  return queuedRender;
}

async function addFocusedLayer(chartId: ChartId): Promise<void> {
  const chart = CHART_DEFINITIONS.find((item) => item.id === chartId);
  if (
    !chart ||
    chart.is3d ||
    chart.id === focusedChartId.value ||
    focusedLayerIds.value.includes(chart.id) ||
    focusedLayerIds.value.length >= FOCUS_LAYER_LIMIT ||
    !renderedChartHasData(chart)
  ) {
    return;
  }
  focusedLayerIds.value = [...focusedLayerIds.value, chart.id];
  await nextTick();
  await renderFocusedChart();
}

async function removeFocusedLayer(chartId: ChartId): Promise<void> {
  if (!focusedLayerIds.value.includes(chartId)) return;
  focusedLayerIds.value = focusedLayerIds.value.filter((id) => id !== chartId);
  await nextTick();
  await renderFocusedChart();
}

async function onFocusedLayerSelect(event: Event): Promise<void> {
  const select = event.currentTarget as HTMLSelectElement | null;
  const value = select?.value as ChartId | "";
  if (!value) return;
  if (select) select.value = "";
  await addFocusedLayer(value);
}

async function openChartFocus(chartId: ChartId): Promise<void> {
  focusReturnEl =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
  focusedChartId.value = chartId;
  focusTool.value = "zoom";
  focusedLayerIds.value = [];
  await nextTick();
  focusZoomButtonEl.value?.focus();
  await renderFocusedChart();
}

async function closeChartFocus(): Promise<void> {
  const source = focusedChartDefinition.value?.host.value ?? null;
  const returnTarget = focusReturnEl;
  focusedChartRenderRevision += 1;
  if (plotly && focusPlotEl.value) {
    purgePlotHost(focusPlotEl.value);
  }
  focusedChartId.value = null;
  focusedLayerIds.value = [];
  focusReturnEl = null;
  await nextTick();
  scheduleCursorVisualUpdate();
  if (source && plotHostVisible(source)) queueLifecycleResize(source);
  if (returnTarget?.isConnected) returnTarget.focus();
}

async function setFocusTool(tool: FocusTool): Promise<void> {
  focusTool.value = tool;
  if (!plotly || !focusPlotEl.value) return;
  await plotly.relayout(focusPlotEl.value, { dragmode: tool });
}

async function resetFocusedChart(): Promise<void> {
  const chart = focusedChartDefinition.value;
  if (!plotly || !focusPlotEl.value || !chart) return;
  const reset: Record<string, boolean> = chart.is3d
    ? {
        "scene.xaxis.autorange": true,
        "scene.yaxis.autorange": true,
        "scene.zaxis.autorange": true,
      }
    : { "xaxis.autorange": true, "yaxis.autorange": true };
  const layout = (focusPlotEl.value as unknown as PlotlyTypes.PlotlyHTMLElement)
    .layout;
  for (const key of Object.keys(layout ?? {})) {
    if (/^[xy]axis\d+$/.test(key)) reset[`${key}.autorange`] = true;
  }
  await plotly.relayout(focusPlotEl.value, reset);
}

function onWindowKeydown(event: KeyboardEvent): void {
  const eventTarget = event.target;
  if (event.key === "Escape" && alertsInspectorOpen.value) {
    event.preventDefault();
    void closeAlertsInspector();
    return;
  }
  if (
    event.key === "Escape" &&
    analysisDrawerDesktop.value &&
    analysisDrawerOpen.value &&
    !analysisDrawerPinned.value &&
    eventTarget instanceof Node &&
    analysisDrawerEl.value?.contains(eventTarget)
  ) {
    event.preventDefault();
    void closeAnalysisDrawer();
    return;
  }
  if (
    event.key === "Escape" &&
    (selectedRange.value !== null ||
      pendingRangeStartS.value !== null ||
      rangeAnalysisArmed.value)
  ) {
    event.preventDefault();
    clearRangeAnalysis();
    return;
  }
  if (event.key === "Escape" && linkedCursor.pinned.value) {
    event.preventDefault();
    linkedCursor.release();
    return;
  }
  if (focusedChartId.value === null) return;
  if (event.key === "Escape") {
    event.preventDefault();
    void closeChartFocus();
    return;
  }
  if (event.key !== "Tab" || !focusWorkspaceEl.value) return;
  const focusable = Array.from(
    focusWorkspaceEl.value.querySelectorAll<HTMLElement>(
      'button:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
    ),
  );
  if (focusable.length === 0) return;
  const first = focusable[0]!;
  const last = focusable[focusable.length - 1]!;
  const active = document.activeElement;
  if (
    event.shiftKey &&
    (active === first || !focusWorkspaceEl.value.contains(active))
  ) {
    event.preventDefault();
    last.focus();
  } else if (
    !event.shiftKey &&
    (active === last || !focusWorkspaceEl.value.contains(active))
  ) {
    event.preventDefault();
    first.focus();
  }
}

type CursorDatasetKind = "current" | "reference";
type CursorPlotPoint = PlotlyTypes.PlotDatum & {
  customdata?: unknown;
  data?: { meta?: { cursorDataset?: CursorDatasetKind } };
  pointIndex?: number;
};
type CursorPlotEvent = PlotlyTypes.PlotMouseEvent | PlotlyTypes.PlotHoverEvent;

interface CursorBinding {
  chartId: ChartId;
}

const cursorBindings = new Map<HTMLDivElement, CursorBinding>();
const LINKED_CURSOR_SHAPE_NAME = "__gnc_linked_cursor__";
const RANGE_ANALYSIS_SHAPE_NAME = "__gnc_range_analysis__";
let plotLifecycleAnimationFrame: number | null = null;
let visibleChartDrawRevision = 0;
let cursorVisualFrameRequested = false;
const pendingLifecycleResizeHosts = new Set<HTMLDivElement>();
let cursorVisualsActive = false;
let cursorVisualRequestedRevision = 0;
let cursorVisualAppliedRevision = 0;
let cursorVisualUpdateQueue: Promise<void> | null = null;

function chartDefinitionVisible(chart: ChartDefinition): boolean {
  if (displayMode.value !== "charts") return false;
  if (showPanelChrome.value || chart.alwaysVisible) return true;
  return (
    chart.page === activeChartPage.value ||
    (chart.alsoVisibleOn?.includes(activeChartPage.value) ?? false)
  );
}

function updateLivePlotRootCount(): void {
  livePlotRootCount.value = livePlotHosts.size;
  if (livePlotHosts.size > GNC_LIVE_PLOT_ROOT_BUDGET) {
    throw new Error(
      `GNC live Plotly root budget exceeded: ${livePlotHosts.size}/${GNC_LIVE_PLOT_ROOT_BUDGET}`,
    );
  }
}

function markPlotHostLive(host: HTMLDivElement | null): void {
  if (!host) return;
  livePlotHosts.add(host);
  updateLivePlotRootCount();
}

function chartForHost(host: HTMLDivElement): ChartDefinition | null {
  return CHART_DEFINITIONS.find((chart) => chart.host.value === host) ?? null;
}

function plotHostVisible(host: HTMLDivElement): boolean {
  if (
    host === focusPlotEl.value &&
    focusedChartDefinition.value !== null &&
    displayMode.value === "charts"
  ) {
    return true;
  }
  const chart = chartForHost(host);
  return chart !== null && chartDefinitionVisible(chart);
}

function forgetPlotHost(host: HTMLDivElement): void {
  pendingLifecycleResizeHosts.delete(host);
  if (cursorBindings.has(host)) unbindChartCursorEvents(host);
  livePlotHosts.delete(host);
  updateLivePlotRootCount();
}

function purgePlotHost(host: HTMLDivElement): void {
  if (plotly) plotly.purge(host);
  forgetPlotHost(host);
}

function purgeHiddenPlotRoots(): void {
  for (const host of [...livePlotHosts]) {
    if (!plotHostVisible(host)) purgePlotHost(host);
  }
}

function resolvePlotEventTime(
  chart: ChartDefinition,
  event: CursorPlotEvent,
): number | null {
  const point = event.points?.[0] as CursorPlotPoint | undefined;
  if (!point) return null;
  const isTrajectory =
    chart.cursorMode === "trajectory2d" || chart.cursorMode === "trajectory3d";
  let candidate: unknown = isTrajectory ? point.customdata : point.x;
  if (
    isTrajectory &&
    !(typeof candidate === "number" && Number.isFinite(candidate))
  ) {
    const datasetKind = point.data?.meta?.cursorDataset;
    const dataset =
      datasetKind === "current"
        ? lab.currentTrajectory
        : datasetKind === "reference"
          ? lab.referenceTrajectory
          : null;
    candidate = dataset?.samples[point.pointIndex ?? -1]?.t;
  }
  return typeof candidate === "number" && Number.isFinite(candidate)
    ? candidate
    : null;
}

function bindChartCursorEvents(
  chart: ChartDefinition,
  host = chart.host.value,
): void {
  if (!host) return;
  const plotHost = host as unknown as PlotlyTypes.PlotlyHTMLElement;
  if (typeof plotHost.on !== "function") return;
  if (cursorBindings.has(host)) unbindChartCursorEvents(host);
  plotHost.on("plotly_hover", (event) => {
    const timeS = resolvePlotEventTime(chart, event);
    if (timeS !== null) linkedCursor.preview(timeS, chart.id);
  });
  plotHost.on("plotly_click", (event) => {
    const timeS = resolvePlotEventTime(chart, event);
    if (timeS === null) return;
    if (rangeAnalysisArmed.value) {
      setRangeEndpoint(timeS);
      return;
    }
    linkedCursor.pin(timeS, chart.id);
  });
  plotHost.on("plotly_unhover", () => {
    linkedCursor.clearPreview();
  });
  cursorBindings.set(host, { chartId: chart.id });
}

function unbindChartCursorEvents(host: HTMLDivElement): void {
  const plotHost = host as unknown as PlotlyTypes.PlotlyHTMLElement;
  if (typeof plotHost.removeAllListeners === "function") {
    plotHost.removeAllListeners("plotly_hover");
    plotHost.removeAllListeners("plotly_click");
    plotHost.removeAllListeners("plotly_unhover");
  }
  cursorBindings.delete(host);
}

function bindVisibleChartCursorEvents(): void {
  for (const chart of CHART_DEFINITIONS) {
    if (chartDefinitionVisible(chart)) bindChartCursorEvents(chart);
  }
}

function isLinkedCursorTrace(trace: PlotlyTypes.Data): boolean {
  const meta = (trace as unknown as { meta?: unknown }).meta;
  return (
    typeof meta === "object" &&
    meta !== null &&
    (meta as { linkedCursor?: unknown }).linkedCursor === true
  );
}

function linkedCursorMarkerTraces(
  chart: ChartDefinition,
  timeS: number,
): PlotlyTypes.Data[] {
  if (
    chart.cursorMode !== "trajectory2d" &&
    chart.cursorMode !== "trajectory3d"
  ) {
    return [];
  }
  const traces: PlotlyTypes.Data[] = [];
  const datasets = [
    {
      dataset: lab.referenceTrajectory,
      color: PALETTE.reference,
      symbol: "diamond",
      name: "reference",
    },
    {
      dataset: lab.currentTrajectory,
      color: PALETTE.accent,
      symbol: "circle",
      name: "current",
    },
  ] as const;
  for (const source of datasets) {
    if (!source.dataset?.samples.length) continue;
    const sample =
      source.dataset.samples[closestSampleIndex(source.dataset.samples, timeS)];
    if (!sample) continue;
    const northM = sample.north_m;
    const eastM = sample.east_m;
    const altitudeM = sample.alt;
    if (
      !Number.isFinite(northM) ||
      !Number.isFinite(eastM) ||
      !Number.isFinite(altitudeM)
    ) {
      continue;
    }
    const northKm = northM! / 1000;
    const eastKm = eastM! / 1000;
    const upKm = altitudeM / 1000;
    const rangeKm = Math.hypot(northKm, eastKm);
    if (![northKm, eastKm, upKm, rangeKm].every(Number.isFinite)) continue;
    const common = {
      mode: "markers",
      marker: {
        size: chart.cursorMode === "trajectory3d" ? 6 : 9,
        color: source.color,
        symbol: source.symbol,
        line: { color: PALETTE.textPrimary, width: 1 },
      },
      hoverinfo: "skip",
      showlegend: false,
      name: `linked cursor ${source.name}`,
      meta: { linkedCursor: true, presentationOnly: true },
    };
    traces.push(
      chart.cursorMode === "trajectory3d"
        ? ({
            ...common,
            x: [eastKm],
            y: [northKm],
            z: [upKm],
            type: "scatter3d",
          } as unknown as PlotlyTypes.Data)
        : ({
            ...common,
            x: [rangeKm],
            y: [upKm],
            type: "scatter",
          } as unknown as PlotlyTypes.Data),
    );
  }
  return traces;
}

async function syncCursorOnHost(
  chart: ChartDefinition,
  host: HTMLDivElement,
): Promise<void> {
  if (!plotly || !plotHostVisible(host)) return;
  const plotHost = host as unknown as PlotlyTypes.PlotlyHTMLElement;
  const existingData = plotHost.data ?? [];
  const markerIndices: number[] = [];
  existingData.forEach((trace, index) => {
    if (isLinkedCursorTrace(trace)) markerIndices.push(index);
  });
  if (markerIndices.length > 0 && typeof plotly.deleteTraces === "function") {
    await plotly.deleteTraces(host, markerIndices);
  }

  const timeS = linkedCursor.cursorTimeS.value;
  if (
    chart.cursorMode === "trajectory2d" ||
    chart.cursorMode === "trajectory3d"
  ) {
    if (timeS !== null && typeof plotly.addTraces === "function") {
      const markerTraces = linkedCursorMarkerTraces(chart, timeS);
      if (markerTraces.length > 0) await plotly.addTraces(host, markerTraces);
    }
    return;
  }

  const currentShapes = Array.isArray(plotHost.layout?.shapes)
    ? plotHost.layout.shapes
    : [];
  const preservedShapes = currentShapes.filter(
    (shape) =>
      ![LINKED_CURSOR_SHAPE_NAME, RANGE_ANALYSIS_SHAPE_NAME].includes(
        (shape as Partial<PlotlyTypes.Shape> & { name?: string }).name ?? "",
      ),
  );
  const range = selectedRange.value;
  const rangeShape =
    range === null
      ? []
      : [
          {
            name: RANGE_ANALYSIS_SHAPE_NAME,
            type: "rect",
            xref: "x",
            yref: "paper",
            x0: range.startS,
            x1: range.endS,
            y0: 0,
            y1: 1,
            fillcolor: "rgba(79, 184, 214, 0.12)",
            line: { color: "rgba(79, 184, 214, 0.35)", width: 1 },
            layer: "below",
          } as Partial<PlotlyTypes.Shape> & { name: string },
        ];
  const nextShapes =
    timeS === null
      ? [...preservedShapes, ...rangeShape]
      : [
          ...preservedShapes,
          ...rangeShape,
          {
            name: LINKED_CURSOR_SHAPE_NAME,
            type: "line",
            xref: "x",
            yref: "paper",
            x0: timeS,
            x1: timeS,
            y0: 0,
            y1: 1,
            line: {
              color: linkedCursor.pinned.value
                ? PALETTE.textPrimary
                : PALETTE.accent,
              width: 1,
              dash: linkedCursor.pinned.value ? "solid" : "dot",
            },
          } as Partial<PlotlyTypes.Shape> & { name: string },
        ];
  await plotly.relayout(host, { shapes: nextShapes });
}

async function updateVisibleCursorVisuals(): Promise<void> {
  if (!plotly) return;
  const focused = focusedChartDefinition.value;
  if (focused && focusPlotEl.value) {
    await syncCursorOnHost(focused, focusPlotEl.value);
    return;
  }
  await Promise.all(
    CHART_DEFINITIONS.filter(
      (chart) => chartDefinitionVisible(chart) && chart.host.value,
    ).map((chart) => syncCursorOnHost(chart, chart.host.value!)),
  );
}

function ensureCursorVisualUpdateQueue(): Promise<void> {
  if (cursorVisualUpdateQueue) return cursorVisualUpdateQueue;
  const running = async () => {
    while (cursorVisualAppliedRevision < cursorVisualRequestedRevision) {
      const applyingRevision = cursorVisualRequestedRevision;
      cursorVisualsActive = linkedCursor.hasCursor.value;
      await updateVisibleCursorVisuals();
      cursorVisualAppliedRevision = applyingRevision;
    }
  };
  let tracked: Promise<void>;
  tracked = running().finally(() => {
    if (cursorVisualUpdateQueue === tracked) cursorVisualUpdateQueue = null;
  });
  cursorVisualUpdateQueue = tracked;
  return cursorVisualUpdateQueue;
}

async function queueCursorVisualUpdate(): Promise<void> {
  const requestedRevision = ++cursorVisualRequestedRevision;
  while (cursorVisualAppliedRevision < requestedRevision) {
    await ensureCursorVisualUpdateQueue();
  }
}

function scheduleCursorVisualUpdate(): void {
  if (!linkedCursor.hasCursor.value && !cursorVisualsActive) return;
  cursorVisualFrameRequested = true;
  schedulePlotLifecycleFrame();
}

function queueLifecycleResize(host: HTMLDivElement | null): void {
  if (!host || !plotHostVisible(host)) return;
  pendingLifecycleResizeHosts.add(host);
  schedulePlotLifecycleFrame();
}

function schedulePlotLifecycleFrame(): void {
  if (plotLifecycleAnimationFrame !== null) return;
  const requestFrame =
    window.requestAnimationFrame ??
    ((callback: FrameRequestCallback) => window.setTimeout(callback, 0));
  plotLifecycleAnimationFrame = requestFrame(() => {
    plotLifecycleAnimationFrame = null;
    const resizeHosts = [...pendingLifecycleResizeHosts];
    pendingLifecycleResizeHosts.clear();
    const updateCursor = cursorVisualFrameRequested;
    cursorVisualFrameRequested = false;
    void Promise.all(
      resizeHosts
        .filter((host) => plotHostVisible(host))
        .map((host) => resizePlotHost(host)),
    ).then(async () => {
      if (updateCursor) await queueCursorVisualUpdate();
    });
  });
}

async function syncCursorVisualsAfterDraw(): Promise<void> {
  bindVisibleChartCursorEvents();
  for (const chart of CHART_DEFINITIONS) {
    if (chartDefinitionVisible(chart)) queueLifecycleResize(chart.host.value);
  }
  scheduleCursorVisualUpdate();
}

// ── J-GNC-LIVE-LAB.CHARTS — mini-chart helpers ──────────────────────
// `mapRunResponse` (sim.ts) now forwards `omega_body` / `fin_deflections`
// / `mach` / `vel_ned` per sample. These helpers extract per-axis
// series so each mini-chart paints reference (compact dashed) + current
// (solid accent) overlays — same Page42Charts dark-theme palette.

/** Body-rate series in deg/s (operator-facing unit). The Python
 *  wire is rad/s; convert once here so the chart axis stays clean. */
function omegaSeries(
  dataset: TelemetryDataset,
  axis: 0 | 1 | 2,
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  const RAD_TO_DEG = 180 / Math.PI;
  for (const s of plotTelemetrySamples(dataset)) {
    if (!s.omega_body) continue;
    t.push(s.t);
    v.push(s.omega_body[axis] * RAD_TO_DEG);
  }
  return { t, v };
}

/** Fin deflection series in deg (operator-facing). Forwarded as rad. */
function finSeries(
  dataset: TelemetryDataset,
  idx: number,
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  const RAD_TO_DEG = 180 / Math.PI;
  for (const s of plotTelemetrySamples(dataset)) {
    if (!s.fin_deflections || idx >= s.fin_deflections.length) continue;
    t.push(s.t);
    v.push(s.fin_deflections[idx]! * RAD_TO_DEG);
  }
  return { t, v };
}

/** Fin count = first non-empty `fin_deflections.length` across the
 *  reference + current datasets. Pad to 4 (the canonical airframe
 *  count) when the wire dropped them (legacy / non-fin allocator). */
const finCount = computed<number>(() => {
  const pick = (d: TelemetryDataset | null): number => {
    if (!d) return 0;
    for (const s of d.samples as TelemetrySample[]) {
      if (s.fin_deflections && s.fin_deflections.length > 0)
        return s.fin_deflections.length;
    }
    return 0;
  };
  return Math.max(
    pick(lab.currentTrajectory),
    pick(lab.referenceTrajectory),
    0,
  );
});

/** Mach + dynamic pressure series. Q is normalised to kPa so the
 *  two axes share a readable y-scale. Pre-CHARTS the operator had
 *  to leave the Live Lab to see either — the whole point of this
 *  slice (Rule #94 — feedback in the same view). */
function envSeries(dataset: TelemetryDataset): {
  t: number[];
  mach: number[];
  qKpa: number[];
} {
  const t: number[] = [];
  const mach: number[] = [];
  const qKpa: number[] = [];
  for (const s of plotTelemetrySamples(dataset)) {
    t.push(s.t);
    mach.push(typeof s.mach === "number" ? s.mach : 0);
    qKpa.push(s.q / 1000);
  }
  return { t, mach, qKpa };
}

// GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase F — guidance-segment transition
// markers painted on EVERY time-axis mini chart (Rule #23: added once in
// miniLayout, inherited by all consumers). Only transitions strictly
// inside the run (startS > 0) draw; single-law runs yield none.
const segmentMarkerBars = computed(() => {
  const cur = lab.currentTrajectory;
  if (!cur?.meta?.guidanceProgramEffective) return [];
  return guidanceProgramTimeline(
    cur.meta.guidanceProgramEffective,
    cur.meta.durationSec ?? 0,
  ).filter((b) => b.activated && Number.isFinite(b.startS) && b.startS > 0);
});

function miniLayout(yLabel: string, height = 160): Partial<PlotlyTypes.Layout> {
  const compact = isCanvasChrome.value;
  const markers = segmentMarkerBars.value;
  const onsets = diagnosisTimeMarkers.value;
  return {
    ...plotSurfaceLayout(),
    autosize: true,
    margin: compact
      ? { t: 2, r: 8, b: 20, l: 36 }
      : { t: 6, r: 16, b: 32, l: 48 },
    showlegend: false,
    xaxis: {
      ...baseAxis,
      title: { text: "t (s)", font: baseAxis.titlefont },
    },
    yaxis: {
      ...baseAxis,
      title: { text: yLabel, font: baseAxis.titlefont },
    },
    height,
    shapes: [
      ...markers.map(
        (b) =>
          ({
            type: "line",
            xref: "x",
            yref: "paper",
            x0: b.startS,
            x1: b.startS,
            y0: 0,
            y1: 1,
            line: {
              color: "rgba(79, 184, 214, 0.45)",
              width: 1,
              dash: "dot",
            },
          }) as Partial<PlotlyTypes.Shape>,
      ),
      // Severity-coloured onset rules. Dashed and drawn `below` the traces so
      // they locate the instant without obscuring the signal being read.
      ...onsets.map(
        (onset) =>
          ({
            name: `${DIAGNOSIS_ONSET_SHAPE_PREFIX}${onset.subsystem}`,
            type: "line",
            xref: "x",
            yref: "paper",
            x0: onset.timeS,
            x1: onset.timeS,
            y0: 0,
            y1: 1,
            layer: "below",
            line: {
              color: diagnosisMarkerColor(onset.status),
              width: 1.25,
              dash: "dash",
            },
          }) as Partial<PlotlyTypes.Shape> & { name: string },
      ),
    ],
    annotations: [
      ...markers.map(
        (b) =>
          ({
            x: b.startS,
            y: 1,
            xref: "x",
            yref: "paper",
            text: b.law_id,
            showarrow: false,
            yanchor: "bottom",
            font: {
              family: "JetBrains Mono, ui-monospace",
              size: 8,
              color: "rgba(79, 184, 214, 0.7)",
            },
          }) as Partial<PlotlyTypes.Annotations>,
      ),
      // The subsystem name rides the rule so the mark is self-identifying: a
      // bare line would say "something happened here" without saying WHO
      // (Rule #88 — the source label must not detach from the value).
      ...onsets.map(
        (onset, index) =>
          ({
            x: onset.timeS,
            y: 0,
            xref: "x",
            yref: "paper",
            // Alternate the vertical offset so onsets close in time do not
            // overprint each other into an unreadable smear.
            yshift: 2 + (index % 2) * 9,
            text: diagnosisOnsetAnnotationText(onset),
            showarrow: false,
            yanchor: "bottom",
            xanchor: "left",
            font: {
              family: "JetBrains Mono, ui-monospace",
              size: 8,
              color: diagnosisMarkerColor(onset.status),
            },
          }) as Partial<PlotlyTypes.Annotations>,
      ),
    ],
  };
}

async function drawNoSeries(
  P: typeof import("plotly.js-dist-min"),
  el: HTMLDivElement,
  yLabel: string,
  height: number,
): Promise<void> {
  const layout = miniLayout(yLabel, height);
  layout.xaxis = { ...layout.xaxis, range: [0, 1] };
  layout.yaxis = { ...layout.yaxis, range: [0, 1] };
  // The empty-chart placeholder forces a [0,1] axis, so every marker inherited
  // from `miniLayout` would sit off-canvas or — worse — land at a meaningless
  // coordinate inside it. Drop them: a chart with no series has no instant to
  // point at, and a rule the operator cannot relate to data is noise (Rule #36).
  layout.shapes = [];
  layout.annotations = [
    {
      x: 0.5,
      y: 0.52,
      xref: "paper",
      yref: "paper",
      text: t("gncLiveLab.chartNoSeries"),
      showarrow: false,
      font: {
        family: "JetBrains Mono, ui-monospace",
        size: 11,
        color: PALETTE.text,
      },
      bgcolor: "rgba(6, 7, 8, 0.7)",
      bordercolor: "rgba(79, 184, 214, 0.25)",
      borderpad: 4,
    } as Partial<PlotlyTypes.Annotations>,
  ];
  await P.react(el, [], layout, {
    responsive: true,
    displayModeBar: false,
  });
}

/** Pair a reference (compact dashed grey) + current (solid accent) trace for
 *  a single signal extracted by `extract(dataset)`. Skips refs the
 *  store hasn't filled yet so a half-resolved Lab still renders. */
function pairedTraces(
  extract: (d: TelemetryDataset) => { t: number[]; v: number[] },
  refLabel: string,
  curLabel: string,
  colorOverride?: string,
): PlotlyTypes.Data[] {
  const out: PlotlyTypes.Data[] = [];
  const color = colorOverride ?? PALETTE.accent;
  if (lab.referenceTrajectory) {
    const { t, v } = extract(lab.referenceTrajectory);
    if (t.length > 0) {
      out.push({
        x: t,
        y: v,
        type: "scatter",
        mode: "lines",
        line: referenceLine(1.5),
        hovertemplate: `%{x:.1f}s · %{y:.2f}<extra>${refLabel}</extra>`,
        name: refLabel,
      } as unknown as PlotlyTypes.Data);
    }
  }
  if (lab.currentTrajectory) {
    const { t, v } = extract(lab.currentTrajectory);
    if (t.length > 0) {
      out.push({
        x: t,
        y: v,
        type: "scatter",
        mode: "lines",
        line: { color, width: 2 },
        hovertemplate: `%{x:.1f}s · %{y:.2f}<extra>${curLabel}</extra>`,
        name: curLabel,
      } as unknown as PlotlyTypes.Data);
    }
  }
  return out;
}

function traceSamples(dataset: TelemetryDataset): GncTraceSample[] {
  return [...plotTraceSamples(dataset)];
}

function traceVecSeries(
  dataset: TelemetryDataset,
  pick: (sample: GncTraceSample) => GncTraceVec3 | null,
  axis: 0 | 1 | 2,
  scale = 1,
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  for (const sample of traceSamples(dataset)) {
    const vec = pick(sample);
    if (!vec) continue;
    const value = vec[axis] * scale;
    if (!Number.isFinite(value)) continue;
    t.push(sample.t);
    v.push(value);
  }
  return { t, v };
}

function traceArraySeries(
  dataset: TelemetryDataset,
  pick: (sample: GncTraceSample) => number[] | null,
  idx: number,
  scale = 1,
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  for (const sample of traceSamples(dataset)) {
    const arr = pick(sample);
    if (!arr || idx >= arr.length) continue;
    const raw = arr[idx];
    if (typeof raw !== "number") continue;
    const value = raw * scale;
    if (!Number.isFinite(value)) continue;
    t.push(sample.t);
    v.push(value);
  }
  return { t, v };
}

function traceScalarSeries(
  dataset: TelemetryDataset,
  pick: (sample: GncTraceSample) => number | null,
  scale = 1,
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  for (const sample of traceSamples(dataset)) {
    const raw = pick(sample);
    if (typeof raw !== "number") continue;
    const value = raw * scale;
    if (!Number.isFinite(value)) continue;
    t.push(sample.t);
    v.push(value);
  }
  return { t, v };
}

function sampleScalarSeries(
  dataset: TelemetryDataset,
  pick: (sample: TelemetrySample) => number | null | undefined,
  scale = 1,
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  for (const sample of plotTelemetrySamples(dataset)) {
    const raw = pick(sample);
    if (typeof raw !== "number") continue;
    const value = raw * scale;
    if (!Number.isFinite(value)) continue;
    t.push(sample.t);
    v.push(value);
  }
  return { t, v };
}

function sampleVecSeries(
  dataset: TelemetryDataset,
  pick: (sample: TelemetrySample) => number[] | null | undefined,
  axis: 0 | 1 | 2,
  scale = 1,
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  for (const sample of plotTelemetrySamples(dataset)) {
    const arr = pick(sample);
    if (!arr || axis >= arr.length) continue;
    const raw = arr[axis];
    if (typeof raw !== "number") continue;
    const value = raw * scale;
    if (!Number.isFinite(value)) continue;
    t.push(sample.t);
    v.push(value);
  }
  return { t, v };
}

function traceOrSampleScalarSeries(
  dataset: TelemetryDataset,
  tracePick: (sample: GncTraceSample) => number | null,
  samplePick: (sample: TelemetrySample) => number | null | undefined,
  scale = 1,
): { t: number[]; v: number[] } {
  const fromTrace = traceScalarSeries(dataset, tracePick, scale);
  if (fromTrace.t.length > 0) return fromTrace;
  return sampleScalarSeries(dataset, samplePick, scale);
}

function traceOrSampleVecSeries(
  dataset: TelemetryDataset,
  tracePick: (sample: GncTraceSample) => GncTraceVec3 | null,
  samplePick: (sample: TelemetrySample) => number[] | null | undefined,
  axis: 0 | 1 | 2,
  scale = 1,
): { t: number[]; v: number[] } {
  const fromTrace = traceVecSeries(dataset, tracePick, axis, scale);
  if (fromTrace.t.length > 0) return fromTrace;
  return sampleVecSeries(dataset, samplePick, axis, scale);
}

function traceVecNormSeries(
  dataset: TelemetryDataset,
  pick: (sample: GncTraceSample) => GncTraceVec3 | null,
  scale = 1,
): { t: number[]; v: number[] } {
  return traceScalarSeries(
    dataset,
    (sample) => {
      const vec = pick(sample);
      if (!vec) return null;
      return Math.hypot(vec[0], vec[1], vec[2]);
    },
    scale,
  );
}

function firstTraceDataset(): TelemetryDataset | null {
  if (lab.currentTrajectory?.gncTrace?.length) return lab.currentTrajectory;
  if (lab.referenceTrajectory?.gncTrace?.length) return lab.referenceTrajectory;
  return null;
}

const traceFinCount = computed<number>(() => {
  const pick = (d: TelemetryDataset | null): number => {
    if (!d?.gncTrace) return 0;
    for (const sample of d.gncTrace) {
      if (sample.actuator.fin_cmd.length > 0)
        return sample.actuator.fin_cmd.length;
      if (sample.actual.fin_deflections.length > 0)
        return sample.actual.fin_deflections.length;
    }
    return 0;
  };
  return Math.max(
    pick(lab.currentTrajectory),
    pick(lab.referenceTrajectory),
    0,
  );
});

// Per-axis colours for the omega chart (roll/pitch/yaw differentiation
// matters more than reference-vs-current — operator already knows the
// reference is compact-dashed). Pitch is the accent (most-watched axis on a
// tail-controlled missile); roll + yaw stay muted.
const OMEGA_COLORS = ["#aaa48a", PALETTE.accent, "#c4a3a3"] as const; // roll / pitch / yaw
const TRACE_AXIS_COLORS = [PALETTE.accent, "#d8a83a", "#c4a3a3"] as const;

// ── J-GNC-SURFACE Work A — terminal-guidance badge (Rule #56) ─────────
// APN vs pure PN is a run-level fact read back from the trace; the badge
// over the terminal page reflects what the guidance law ACTUALLY did
// this run (has_opn / is_augmented_pn), never a static label.
const currentIsAugmentedPn = computed<boolean>(() =>
  isAugmentedPnRun(lab.currentTrajectory?.gncTrace ?? []),
);

// ── J-GNC-LIVE-LAB.CHARTS — hero 3D + acceleration + attitude helpers ─

/**
 * Spatially honest NED projection. A spatial line exists only where the
 * source published finite time, altitude, north, and east coordinates.
 */
function finiteTrajectoryXYZ(dataset: TelemetryDataset): {
  east: number[];
  north: number[];
  up: number[];
  timeS: number[];
} {
  const east: number[] = [];
  const north: number[] = [];
  const up: number[] = [];
  const timeS: number[] = [];
  for (const sample of plotTelemetrySamples(dataset)) {
    if (
      !Number.isFinite(sample.t) ||
      !Number.isFinite(sample.alt) ||
      !Number.isFinite(sample.north_m) ||
      !Number.isFinite(sample.east_m)
    ) {
      continue;
    }
    east.push(sample.east_m! / 1000);
    north.push(sample.north_m! / 1000);
    up.push(sample.alt / 1000);
    timeS.push(sample.t);
  }
  return { east, north, up, timeS };
}

/**
 * Acceleration g-load series. The mapper computes `g` from the central
 * finite-difference of `vel_ned` (Rule #51 D1-C); we just forward it
 * here so the chart reads the SAME number the scrubber + the operator
 * tooltip already use. Return shape (`{t, v}`) matches `pairedTraces`
 * extractor signature so the same overlay machinery reuses bit-exact.
 */
function accelSeries(dataset: TelemetryDataset): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of plotTelemetrySamples(dataset)) {
    t.push(s.t);
    v.push(s.g);
  }
  return { t, v };
}

/**
 * Euler attitude series per axis (pitch/roll/yaw). Forwarded as deg —
 * the operator-facing unit. The wire field is already deg (mapper
 * converts from quaternion via `quatToEulerDeg`).
 */
function attSeries(
  dataset: TelemetryDataset,
  axis: "pitch" | "roll" | "yaw",
): { t: number[]; v: number[] } {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of plotTelemetrySamples(dataset)) {
    t.push(s.t);
    v.push(s[axis]);
  }
  return { t, v };
}

// ── Rule #17 acceptance metrics (Jackson §VII thresholds) ────────────
//
// Eight canonical metrics graded against the Jackson §VII thresholds.
// The threshold map is the SINGLE source of truth — adding a new metric
// here automatically grades it. The grades feed both the inline badges
// (✓/✗) and the per-cell colour (success/danger).

/** Metric descriptor: key + label + unit + threshold + good direction. */
interface AcceptanceMetricSpec {
  key: keyof import("@/api/sim").AcceptanceReport;
  labelKey: string;
  unit: string;
  /** Single threshold value (omitted when the metric has no fail line). */
  threshold?: number;
  /** Direction the metric must NOT cross to pass.
   *  - `'lte'` = metric must be ≤ threshold (e.g. rise_time, overshoot).
   *  - `'gte'` = metric must be ≥ threshold (e.g. gain_margin, phase_margin).
   *  - `undefined` = no PASS/FAIL grade (informational only).
   */
  direction?: "lte" | "gte";
  /** Optional `.toFixed(N)` for the display value. Defaults to 2. */
  decimals?: number;
}

/**
 * Rule #17 canonical 8 metrics in display order. Thresholds match the
 * Jackson §VII column in `py_glue/m13_py/server/acceptance.py`. Six
 * carry a fail line (the 8 minus `command_to_motion_lag_ms` which is
 * design-target-specific — see Rule #17 prose). Order: time-domain
 * first (rise/settle/overshoot/ss-error), then cross-coupling, then
 * the stability margins (GM/PM), then lag.
 */
const ACCEPTANCE_METRICS: ReadonlyArray<AcceptanceMetricSpec> = [
  {
    key: "rise_time_s",
    labelKey: "gncLiveLab.acceptRise",
    unit: "s",
    decimals: 3,
  },
  {
    key: "settling_time_s",
    labelKey: "gncLiveLab.acceptSettle",
    unit: "s",
    decimals: 3,
  },
  {
    key: "overshoot_pct",
    labelKey: "gncLiveLab.acceptOvershoot",
    unit: "%",
    threshold: 30,
    direction: "lte",
    decimals: 1,
  },
  {
    key: "steady_state_error_pct",
    labelKey: "gncLiveLab.acceptSSError",
    unit: "%",
    threshold: 5,
    direction: "lte",
    decimals: 2,
  },
  {
    key: "cross_coupling_pct",
    labelKey: "gncLiveLab.acceptCrossCoupling",
    unit: "%",
    threshold: 10,
    direction: "lte",
    decimals: 2,
  },
  {
    key: "gain_margin_db",
    labelKey: "gncLiveLab.acceptGM",
    unit: "dB",
    threshold: 6,
    direction: "gte",
    decimals: 1,
  },
  {
    key: "phase_margin_deg",
    labelKey: "gncLiveLab.acceptPM",
    unit: "°",
    threshold: 30,
    direction: "gte",
    decimals: 1,
  },
  {
    key: "command_to_motion_lag_ms",
    labelKey: "gncLiveLab.acceptLag",
    unit: "ms",
    decimals: 1,
  },
] as const;

/**
 * Render-row for one acceptance metric. `text` is the formatted value
 * (or the dash sentinel when null/NaN — Rule #36). `passText` is the
 * threshold rendered the same way ("≤ 30%" / "≥ 6 dB" / "—"). `state`
 * is the badge style: pass / fail / unscored.
 */
interface AcceptanceRow {
  key: AcceptanceMetricSpec["key"];
  label: string;
  text: string;
  passText: string;
  state: "pass" | "fail" | "unscored";
}

interface AcceptanceContext {
  text: string;
  state: "neutral" | "warn" | "danger";
}

const acceptanceRows = computed<AcceptanceRow[]>(() => {
  const report = lab.currentAcceptance;
  return ACCEPTANCE_METRICS.map<AcceptanceRow>((spec) => {
    const v = report?.[spec.key];
    const num = typeof v === "number" && Number.isFinite(v) ? v : null;
    const dec = spec.decimals ?? 2;
    const text = num === null ? "—" : `${num.toFixed(dec)} ${spec.unit}`;
    let passText = "—";
    let state: AcceptanceRow["state"] = "unscored";
    if (spec.threshold !== undefined && spec.direction !== undefined) {
      const op = spec.direction === "lte" ? "≤" : "≥";
      passText = `${op} ${spec.threshold} ${spec.unit}`;
      if (num !== null) {
        const pass =
          spec.direction === "lte"
            ? num <= spec.threshold
            : num >= spec.threshold;
        state = pass ? "pass" : "fail";
      }
    }
    return { key: spec.key, label: t(spec.labelKey), text, passText, state };
  });
});

/** Has the operator's current run resolved a Rule #17 grade? */
const acceptanceAvailable = computed<boolean>(
  () => lab.currentAcceptance !== null,
);

type GainSourceMode = "static" | "schedule";

const selectedGainSourceMode = computed<GainSourceMode>(() => {
  const flag = (
    gnc.draft.control as { gainScheduleEnabled?: boolean } | undefined
  )?.gainScheduleEnabled;
  if (flag === true) return "schedule";
  return "static";
});

/**
 * The server acceptance block is a canonical controller-class benchmark; it
 * is not recomputed from the operator's scalar gains or schedule. Therefore a
 * Schedule run must not display those numbers as if they graded that table.
 */
const acceptanceMetricsVisible = computed<boolean>(
  () =>
    acceptanceAvailable.value && selectedGainSourceMode.value !== "schedule",
);

const effectiveGainSourceText = computed<string>(() => {
  if (selectedGainSourceMode.value === "static") {
    return t("gncLiveLab.acceptEffectiveStatic");
  }
  if (selectedGainSourceMode.value === "schedule") {
    return t("gncLiveLab.acceptEffectiveSchedule");
  }
  return t("gncLiveLab.acceptEffectiveStatic");
});

/**
 * Pass count summary — how many graded metrics passed Jackson §VII.
 * Used in the section header so the operator sees `4/6 pass` without
 * scanning the badge grid.
 */
const acceptanceTally = computed<{ pass: number; graded: number }>(() => {
  let pass = 0;
  let graded = 0;
  for (const row of acceptanceRows.value) {
    if (row.state === "pass") {
      pass += 1;
      graded += 1;
    } else if (row.state === "fail") {
      graded += 1;
    }
  }
  return { pass, graded };
});

const acceptanceContext = computed<AcceptanceContext | null>(() => {
  if (!acceptanceMetricsVisible.value) return null;
  const event = lab.currentTrajectory?.meta.impactEvent ?? null;
  if (event?.kind === "horizon") {
    return {
      text: t("gncLiveLab.acceptHorizonNote"),
      state: "warn",
    };
  }
  if (event?.kind === "failed") {
    return {
      text: t("gncLiveLab.acceptFailedNote"),
      state: "danger",
    };
  }
  return {
    text: t("gncLiveLab.acceptControllerOnly"),
    state: "neutral",
  };
});

interface RunEndStateCard {
  key: string;
  label: string;
  title: string;
  detail: string;
  kind: ImpactEvent["kind"];
  state: "ok" | "warn" | "danger";
}

interface ResultSummary {
  rangeKm: number | null;
  northKm: number | null;
  eastKm: number | null;
  apogeeKm: number | null;
  timeToApogeeS: number | null;
  minAltitudeM: number | null;
  impactAltitudeM: number | null;
  launchWorldAltitudeM: number | null;
  endWorldAltitudeM: number | null;
  targetWorldAltitudeM: number | null;
  timeOfCpaS: number | null;
  timeOfTargetReachS: number | null;
  peakG: number | null;
  timeToPeakGS: number | null;
  maxQKpa: number | null;
  timeToMaxQS: number | null;
  maxMach: number | null;
  maxSpeedMps: number | null;
  maxClimbMps: number | null;
  maxDescentMps: number | null;
  flightTimeS: number | null;
  missM: number | null;
  targetEntryRangeM: number | null;
  missVerticalM: number | null;
  terminalSpeedMps: number | null;
  maxAlphaDeg: number | null;
  maxBetaDeg: number | null;
  maxCA: number | null;
  maxCN: number | null;
  maxCM: number | null;
  maxBodyForceKn: number | null;
  maxBodyMomentKnM: number | null;
  maxPitchDeg: number | null;
  maxRollDeg: number | null;
  maxYawDeg: number | null;
  maxRollRateDegS: number | null;
  maxPitchRateDegS: number | null;
  maxYawRateDegS: number | null;
  maxFinDeg: number | null;
  maxFinCommandDeg: number | null;
  saturationSamples: number | null;
  controlSaturationSamples: number | null;
  maxGuidanceCommandG: number | null;
  maxControlMomentNm: number | null;
  maxNavCovarianceTrace: number | null;
  maxInnovationNorm: number | null;
  maxTickMs: number | null;
  // J-GNC-SURFACE-OUTPUTS — previously-hidden simulation outputs on the
  // wire (SnapshotOut + gnc_trace) that the Data matrix never surfaced.
  // Each self-hides ("—") when its source sample field is absent (Rule #36).
  maxThrustKn: number | null;
  massConsumedKg: number | null;
  maxMassFlowKgS: number | null;
  motorAnomalyTicks: number | null;
  maxDragForceKn: number | null;
  minAirDensityKgM3: number | null;
  minAirTemperatureK: number | null;
  minSpeedOfSoundMps: number | null;
  maxTvcGimbalDeg: number | null;
  maxRcsPulseCount: number | null;
  maxClosingSpeedMps: number | null;
  maxInnovationChi2: number | null;
  maxNavRejections: number | null;
  maxLosFilterRejections: number | null;
}

interface ResultMetricSpec {
  key: keyof ResultSummary;
  groupKey: string;
  labelKey: string;
  unit: string;
  decimals: number;
  lowerIsBetter?: boolean;
}

interface ResultRow {
  key: keyof ResultSummary;
  group: string;
  label: string;
  reference: string;
  current: string;
  delta: string;
  state: "better" | "worse" | "neutral" | "missing";
}

const RESULT_METRICS: ReadonlyArray<ResultMetricSpec> = [
  {
    key: "rangeKm",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.resultRange",
    unit: "km",
    decimals: 2,
  },
  {
    key: "missM",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.resultMiss",
    unit: "m",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "targetEntryRangeM",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.targetEntryRange",
    unit: "m",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "missVerticalM",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.resultMissVertical",
    unit: "m",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "flightTimeS",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.resultFlightTime",
    unit: "s",
    decimals: 2,
  },
  {
    key: "terminalSpeedMps",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.resultTerminalSpeed",
    unit: "m/s",
    decimals: 0,
  },
  {
    key: "northKm",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultNorth",
    unit: "km",
    decimals: 2,
  },
  {
    key: "eastKm",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultEast",
    unit: "km",
    decimals: 2,
  },
  {
    key: "apogeeKm",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultApogee",
    unit: "km",
    decimals: 2,
  },
  {
    key: "timeToApogeeS",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultTimeToApogee",
    unit: "s",
    decimals: 2,
  },
  {
    key: "minAltitudeM",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultMinAltitude",
    unit: "m",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "impactAltitudeM",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultImpactAltitude",
    unit: "m",
    decimals: 1,
  },
  {
    key: "launchWorldAltitudeM",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultLaunchWorldAltitude",
    unit: "m HAE",
    decimals: 1,
  },
  {
    key: "targetWorldAltitudeM",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultTargetWorldAltitude",
    unit: "m HAE",
    decimals: 1,
  },
  {
    key: "endWorldAltitudeM",
    groupKey: "gncLiveLab.resultGroupTrajectory",
    labelKey: "gncLiveLab.resultEndWorldAltitude",
    unit: "m HAE",
    decimals: 1,
  },
  {
    key: "timeOfCpaS",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.resultTimeOfCpa",
    unit: "s",
    decimals: 3,
  },
  {
    key: "timeOfTargetReachS",
    groupKey: "gncLiveLab.resultGroupMission",
    labelKey: "gncLiveLab.resultTimeOfTargetReach",
    unit: "s",
    decimals: 3,
  },
  {
    key: "maxSpeedMps",
    groupKey: "gncLiveLab.resultGroupSpeed",
    labelKey: "gncLiveLab.resultMaxSpeed",
    unit: "m/s",
    decimals: 0,
  },
  {
    key: "maxClimbMps",
    groupKey: "gncLiveLab.resultGroupSpeed",
    labelKey: "gncLiveLab.resultMaxClimb",
    unit: "m/s",
    decimals: 0,
  },
  {
    key: "maxDescentMps",
    groupKey: "gncLiveLab.resultGroupSpeed",
    labelKey: "gncLiveLab.resultMaxDescent",
    unit: "m/s",
    decimals: 0,
  },
  {
    key: "maxMach",
    groupKey: "gncLiveLab.resultGroupSpeed",
    labelKey: "gncLiveLab.resultMaxMach",
    unit: "Mach",
    decimals: 2,
  },
  {
    key: "maxThrustKn",
    groupKey: "gncLiveLab.resultGroupPropulsion",
    labelKey: "gncLiveLab.resultMaxThrust",
    unit: "kN",
    decimals: 1,
  },
  {
    key: "massConsumedKg",
    groupKey: "gncLiveLab.resultGroupPropulsion",
    labelKey: "gncLiveLab.resultMassConsumed",
    unit: "kg",
    decimals: 2,
  },
  {
    key: "maxMassFlowKgS",
    groupKey: "gncLiveLab.resultGroupPropulsion",
    labelKey: "gncLiveLab.resultMaxMassFlow",
    unit: "kg/s",
    decimals: 2,
  },
  {
    key: "motorAnomalyTicks",
    groupKey: "gncLiveLab.resultGroupPropulsion",
    labelKey: "gncLiveLab.resultMotorAnomaly",
    unit: "",
    decimals: 0,
    lowerIsBetter: true,
  },
  {
    key: "peakG",
    groupKey: "gncLiveLab.resultGroupLoads",
    labelKey: "gncLiveLab.resultPeakG",
    unit: "g",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "timeToPeakGS",
    groupKey: "gncLiveLab.resultGroupLoads",
    labelKey: "gncLiveLab.resultTimeToPeakG",
    unit: "s",
    decimals: 2,
  },
  {
    key: "maxQKpa",
    groupKey: "gncLiveLab.resultGroupLoads",
    labelKey: "gncLiveLab.resultMaxQ",
    unit: "kPa",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "timeToMaxQS",
    groupKey: "gncLiveLab.resultGroupLoads",
    labelKey: "gncLiveLab.resultTimeToMaxQ",
    unit: "s",
    decimals: 2,
  },
  {
    key: "maxBodyForceKn",
    groupKey: "gncLiveLab.resultGroupLoads",
    labelKey: "gncLiveLab.resultBodyForce",
    unit: "kN",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxBodyMomentKnM",
    groupKey: "gncLiveLab.resultGroupLoads",
    labelKey: "gncLiveLab.resultBodyMoment",
    unit: "kN*m",
    decimals: 2,
    lowerIsBetter: true,
  },
  {
    key: "maxDragForceKn",
    groupKey: "gncLiveLab.resultGroupLoads",
    labelKey: "gncLiveLab.resultDragForce",
    unit: "kN",
    decimals: 2,
    lowerIsBetter: true,
  },
  {
    key: "maxAlphaDeg",
    groupKey: "gncLiveLab.resultGroupAero",
    labelKey: "gncLiveLab.resultAlpha",
    unit: "deg",
    decimals: 2,
    lowerIsBetter: true,
  },
  {
    key: "maxBetaDeg",
    groupKey: "gncLiveLab.resultGroupAero",
    labelKey: "gncLiveLab.resultBeta",
    unit: "deg",
    decimals: 2,
    lowerIsBetter: true,
  },
  {
    key: "maxCA",
    groupKey: "gncLiveLab.resultGroupAero",
    labelKey: "gncLiveLab.resultCA",
    unit: "",
    decimals: 3,
  },
  {
    key: "maxCN",
    groupKey: "gncLiveLab.resultGroupAero",
    labelKey: "gncLiveLab.resultCN",
    unit: "",
    decimals: 3,
  },
  {
    key: "maxCM",
    groupKey: "gncLiveLab.resultGroupAero",
    labelKey: "gncLiveLab.resultCM",
    unit: "",
    decimals: 3,
  },
  {
    key: "minAirDensityKgM3",
    groupKey: "gncLiveLab.resultGroupAtmosphere",
    labelKey: "gncLiveLab.resultMinDensity",
    unit: "kg/m³",
    decimals: 4,
  },
  {
    key: "minAirTemperatureK",
    groupKey: "gncLiveLab.resultGroupAtmosphere",
    labelKey: "gncLiveLab.resultMinTemperature",
    unit: "K",
    decimals: 1,
  },
  {
    key: "minSpeedOfSoundMps",
    groupKey: "gncLiveLab.resultGroupAtmosphere",
    labelKey: "gncLiveLab.resultMinSpeedOfSound",
    unit: "m/s",
    decimals: 1,
  },
  {
    key: "maxPitchDeg",
    groupKey: "gncLiveLab.resultGroupAttitude",
    labelKey: "gncLiveLab.resultPitch",
    unit: "deg",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxRollDeg",
    groupKey: "gncLiveLab.resultGroupAttitude",
    labelKey: "gncLiveLab.resultRoll",
    unit: "deg",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxYawDeg",
    groupKey: "gncLiveLab.resultGroupAttitude",
    labelKey: "gncLiveLab.resultYaw",
    unit: "deg",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxRollRateDegS",
    groupKey: "gncLiveLab.resultGroupAttitude",
    labelKey: "gncLiveLab.resultRollRate",
    unit: "deg/s",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxPitchRateDegS",
    groupKey: "gncLiveLab.resultGroupAttitude",
    labelKey: "gncLiveLab.resultPitchRate",
    unit: "deg/s",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxYawRateDegS",
    groupKey: "gncLiveLab.resultGroupAttitude",
    labelKey: "gncLiveLab.resultYawRate",
    unit: "deg/s",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxFinDeg",
    groupKey: "gncLiveLab.resultGroupActuators",
    labelKey: "gncLiveLab.resultFinMax",
    unit: "deg",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxFinCommandDeg",
    groupKey: "gncLiveLab.resultGroupActuators",
    labelKey: "gncLiveLab.resultFinCommand",
    unit: "deg",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "saturationSamples",
    groupKey: "gncLiveLab.resultGroupActuators",
    labelKey: "gncLiveLab.resultSaturation",
    unit: "",
    decimals: 0,
    lowerIsBetter: true,
  },
  {
    key: "maxTvcGimbalDeg",
    groupKey: "gncLiveLab.resultGroupActuators",
    labelKey: "gncLiveLab.resultTvcGimbal",
    unit: "deg",
    decimals: 2,
    lowerIsBetter: true,
  },
  {
    key: "maxRcsPulseCount",
    groupKey: "gncLiveLab.resultGroupActuators",
    labelKey: "gncLiveLab.resultRcsPulses",
    unit: "",
    decimals: 0,
    lowerIsBetter: true,
  },
  {
    key: "controlSaturationSamples",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultControlSaturation",
    unit: "",
    decimals: 0,
    lowerIsBetter: true,
  },
  {
    key: "maxGuidanceCommandG",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultGuidanceCommand",
    unit: "g",
    decimals: 2,
    lowerIsBetter: true,
  },
  {
    key: "maxControlMomentNm",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultControlMoment",
    unit: "N*m",
    decimals: 1,
    lowerIsBetter: true,
  },
  {
    key: "maxNavCovarianceTrace",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultNavCovariance",
    unit: "",
    decimals: 3,
    lowerIsBetter: true,
  },
  {
    key: "maxInnovationNorm",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultInnovation",
    unit: "",
    decimals: 3,
    lowerIsBetter: true,
  },
  {
    key: "maxTickMs",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultTick",
    unit: "ms",
    decimals: 3,
    lowerIsBetter: true,
  },
  {
    key: "maxClosingSpeedMps",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultClosingSpeed",
    unit: "m/s",
    decimals: 0,
  },
  {
    key: "maxInnovationChi2",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultInnovationChi2",
    unit: "",
    decimals: 2,
    lowerIsBetter: true,
  },
  {
    key: "maxNavRejections",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultNavRejections",
    unit: "",
    decimals: 0,
    lowerIsBetter: true,
  },
  {
    key: "maxLosFilterRejections",
    groupKey: "gncLiveLab.resultGroupGnc",
    labelKey: "gncLiveLab.resultLosRejections",
    unit: "",
    decimals: 0,
    lowerIsBetter: true,
  },
] as const;

function finiteOrNull(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function maxFinite(values: Array<number | null | undefined>): number | null {
  let out: number | null = null;
  for (const value of values) {
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    out = out === null ? value : Math.max(out, value);
  }
  return out;
}

function minFinite(values: Array<number | null | undefined>): number | null {
  let out: number | null = null;
  for (const value of values) {
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    out = out === null ? value : Math.min(out, value);
  }
  return out;
}

function maxAbsFinite(values: Array<number | null | undefined>): number | null {
  return maxFinite(
    values
      .map((value) => finiteOrNull(value)?.valueOf())
      .map((value) => (typeof value === "number" ? Math.abs(value) : null)),
  );
}

function vecNorm(vec: number[] | null | undefined): number | null {
  if (!vec || vec.length === 0) return null;
  let sum = 0;
  for (const value of vec) {
    if (typeof value !== "number" || !Number.isFinite(value)) return null;
    sum += value * value;
  }
  return Math.sqrt(sum);
}

function timeAtSampleMax(
  samples: TelemetrySample[],
  pick: (sample: TelemetrySample) => number | null | undefined,
): number | null {
  let bestValue = -Infinity;
  let bestTime: number | null = null;
  for (const sample of samples) {
    const value = pick(sample);
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    if (value > bestValue) {
      bestValue = value;
      bestTime = sample.t;
    }
  }
  return bestTime;
}

function summarizeResults(dataset: TelemetryDataset | null): ResultSummary {
  if (!dataset) {
    return {
      rangeKm: null,
      northKm: null,
      eastKm: null,
      apogeeKm: null,
      timeToApogeeS: null,
      minAltitudeM: null,
      impactAltitudeM: null,
      launchWorldAltitudeM: null,
      endWorldAltitudeM: null,
      targetWorldAltitudeM: null,
      timeOfCpaS: null,
      timeOfTargetReachS: null,
      peakG: null,
      timeToPeakGS: null,
      maxQKpa: null,
      timeToMaxQS: null,
      maxMach: null,
      maxSpeedMps: null,
      maxClimbMps: null,
      maxDescentMps: null,
      flightTimeS: null,
      missM: null,
      targetEntryRangeM: null,
      missVerticalM: null,
      terminalSpeedMps: null,
      maxAlphaDeg: null,
      maxBetaDeg: null,
      maxCA: null,
      maxCN: null,
      maxCM: null,
      maxBodyForceKn: null,
      maxBodyMomentKnM: null,
      maxPitchDeg: null,
      maxRollDeg: null,
      maxYawDeg: null,
      maxRollRateDegS: null,
      maxPitchRateDegS: null,
      maxYawRateDegS: null,
      maxFinDeg: null,
      maxFinCommandDeg: null,
      saturationSamples: null,
      controlSaturationSamples: null,
      maxGuidanceCommandG: null,
      maxControlMomentNm: null,
      maxNavCovarianceTrace: null,
      maxInnovationNorm: null,
      maxTickMs: null,
      maxThrustKn: null,
      massConsumedKg: null,
      maxMassFlowKgS: null,
      motorAnomalyTicks: null,
      maxDragForceKn: null,
      minAirDensityKgM3: null,
      minAirTemperatureK: null,
      minSpeedOfSoundMps: null,
      maxTvcGimbalDeg: null,
      maxRcsPulseCount: null,
      maxClosingSpeedMps: null,
      maxInnovationChi2: null,
      maxNavRejections: null,
      maxLosFilterRejections: null,
    };
  }

  const samples = dataset.samples as TelemetrySample[];
  const last = samples.length > 0 ? samples[samples.length - 1] : null;
  const lastNorthM = last?.north_m;
  const lastEastM = last?.east_m;
  const finalRangeKm =
    Number.isFinite(lastNorthM) && Number.isFinite(lastEastM)
      ? Math.hypot(lastNorthM!, lastEastM!) / 1000
      : null;

  let maxFinDeg: number | null = null;
  let saturationSamples = 0;
  let motorAnomalyTicks = 0;
  // First finite vehicle mass = the liftoff mass; the running minimum (below,
  // via minFinite) is the burnout/end mass. Their difference is the total
  // mass expended (propellant + any jettisoned stage). Null when the source
  // carries no mass (Rule #36 — no fabricated propellant figure).
  let massInitial: number | null = null;
  const RAD_TO_DEG = 180 / Math.PI;
  for (const sample of samples) {
    for (const fin of sample.fin_deflections ?? []) {
      const deg = Math.abs(fin * RAD_TO_DEG);
      if (!Number.isFinite(deg)) continue;
      maxFinDeg = maxFinDeg === null ? deg : Math.max(maxFinDeg, deg);
    }
    const saturated =
      sample.any_saturated === true ||
      sample.fin_pos_saturated?.some(Boolean) === true ||
      sample.fin_rate_saturated?.some(Boolean) === true;
    if (saturated) saturationSamples += 1;
    if (sample.motor_anomaly === true) motorAnomalyTicks += 1;
    if (
      massInitial === null &&
      typeof sample.mass === "number" &&
      Number.isFinite(sample.mass)
    ) {
      massInitial = sample.mass;
    }
  }
  const massMin = minFinite(samples.map((sample) => sample.mass));
  const massConsumedKg =
    massInitial !== null && massMin !== null
      ? Math.max(0, massInitial - massMin)
      : null;

  const trace = traceSamples(dataset);
  const maxGuidanceCommandG = maxFinite(
    trace.map((sample) => {
      if (!sample.guidance.has_accel_cmd) return null;
      const norm = vecNorm(sample.guidance.accel_cmd_ned);
      return norm === null ? null : norm / 9.80665;
    }),
  );
  const maxControlMomentNm = maxFinite(
    trace.map((sample) => vecNorm(sample.control.moment_body)),
  );
  const maxFinCommandDeg = maxAbsFinite(
    trace.flatMap((sample) =>
      sample.actuator.fin_cmd.map((v) => v * RAD_TO_DEG),
    ),
  );
  const controlSaturationSamples =
    trace.length > 0
      ? trace.filter((sample) => sample.sat_flag || sample.control.saturated)
          .length
      : null;
  // ── J-GNC-SURFACE-OUTPUTS — closed-loop trace diagnostics ──────────
  // All self-hide (null → "—") when the trace is absent (open-loop /
  // passthrough reference) or the subsystem never fired (Rule #36).
  const maxTvcGimbalDeg = maxAbsFinite(
    trace.flatMap((sample) =>
      sample.actuator.tvc_gimbal.map((v) => v * RAD_TO_DEG),
    ),
  );
  const maxRcsPulseCount = maxFinite(
    trace.map((sample) => sample.actuator.rcs_pulse_count),
  );
  const maxClosingSpeedMps = maxFinite(
    trace.map((sample) =>
      sample.guidance.has_opn_diagnostics
        ? sample.guidance.opn_closing_speed
        : null,
    ),
  );
  const maxInnovationChi2 = maxFinite(
    trace.map((sample) =>
      sample.nav.has_filter_diagnostics ? sample.nav.innovation_chi2 : null,
    ),
  );
  const maxNavRejections = maxFinite(
    trace.map((sample) =>
      sample.nav.has_filter_diagnostics ? sample.nav.rejections_total : null,
    ),
  );
  const maxLosFilterRejections = maxFinite(
    trace.map((sample) => sample.guidance.los_filter_rejections),
  );

  return {
    rangeKm: finiteOrNull(finalRangeKm),
    northKm: finiteOrNull(last?.north_m == null ? null : last.north_m / 1000),
    eastKm: finiteOrNull(last?.east_m == null ? null : last.east_m / 1000),
    apogeeKm: finiteOrNull(dataset.meta.apogee_m / 1000),
    timeToApogeeS: finiteOrNull(samples[dataset.meta.apogeeIndex]?.t),
    minAltitudeM: finiteOrNull(dataset.meta.minAltitudeM),
    impactAltitudeM: finiteOrNull(
      dataset.meta.impactEvent?.altitude_m ?? dataset.meta.impactSite?.alt,
    ),
    launchWorldAltitudeM: finiteOrNull(dataset.meta.launchWorldAltitudeM),
    endWorldAltitudeM: finiteOrNull(dataset.meta.endWorldAltitudeM),
    targetWorldAltitudeM: finiteOrNull(dataset.meta.targetWorldAltitudeM),
    timeOfCpaS: finiteOrNull(dataset.meta.timeOfCpaS),
    timeOfTargetReachS: finiteOrNull(dataset.meta.timeOfTargetReachS),
    peakG: finiteOrNull(dataset.meta.maxG),
    timeToPeakGS: timeAtSampleMax(samples, (sample) => sample.g),
    maxQKpa: finiteOrNull(dataset.meta.max_q_pa / 1000),
    timeToMaxQS: finiteOrNull(samples[dataset.meta.maxQIndex]?.t),
    maxMach: maxFinite(samples.map((sample) => sample.mach)),
    maxSpeedMps: maxFinite(samples.map((sample) => sample.speed)),
    maxClimbMps: maxFinite(samples.map((sample) => sample.vz)),
    maxDescentMps: maxAbsFinite(
      samples.map((sample) => (sample.vz < 0 ? sample.vz : null)),
    ),
    flightTimeS: finiteOrNull(
      dataset.meta.flight_time_s ?? dataset.meta.durationSec,
    ),
    missM:
      dataset.meta.missMetricKind === "target_entry"
        ? null
        : finiteOrNull(dataset.meta.missDistanceM),
    targetEntryRangeM:
      dataset.meta.missMetricKind === "target_entry"
        ? finiteOrNull(dataset.meta.rangeAtTargetReachM)
        : null,
    missVerticalM: finiteOrNull(dataset.meta.missVerticalM),
    terminalSpeedMps: finiteOrNull(
      dataset.meta.terminalVelocityMps ?? last?.speed,
    ),
    maxAlphaDeg: maxAbsFinite(
      samples.map((sample) =>
        sample.alpha == null ? null : sample.alpha * RAD_TO_DEG,
      ),
    ),
    maxBetaDeg: maxAbsFinite(
      samples.map((sample) =>
        sample.beta == null ? null : sample.beta * RAD_TO_DEG,
      ),
    ),
    maxCA: maxAbsFinite(samples.map((sample) => sample.CA)),
    maxCN: maxAbsFinite(samples.map((sample) => sample.CN)),
    maxCM: maxAbsFinite(samples.map((sample) => sample.CM)),
    maxBodyForceKn: maxFinite(
      samples.map((sample) => {
        const norm = vecNorm(sample.forces_body);
        return norm === null ? null : norm / 1000;
      }),
    ),
    maxBodyMomentKnM: maxFinite(
      samples.map((sample) => {
        const norm = vecNorm(sample.moments_body);
        return norm === null ? null : norm / 1000;
      }),
    ),
    maxPitchDeg: maxAbsFinite(samples.map((sample) => sample.pitch)),
    maxRollDeg: maxAbsFinite(samples.map((sample) => sample.roll)),
    maxYawDeg: maxAbsFinite(samples.map((sample) => sample.yaw)),
    maxRollRateDegS: maxAbsFinite(
      samples.map((sample) =>
        sample.omega_body?.[0] == null
          ? null
          : sample.omega_body[0] * RAD_TO_DEG,
      ),
    ),
    maxPitchRateDegS: maxAbsFinite(
      samples.map((sample) =>
        sample.omega_body?.[1] == null
          ? null
          : sample.omega_body[1] * RAD_TO_DEG,
      ),
    ),
    maxYawRateDegS: maxAbsFinite(
      samples.map((sample) =>
        sample.omega_body?.[2] == null
          ? null
          : sample.omega_body[2] * RAD_TO_DEG,
      ),
    ),
    maxFinDeg,
    maxFinCommandDeg,
    saturationSamples: samples.length > 0 ? saturationSamples : null,
    controlSaturationSamples,
    maxGuidanceCommandG,
    maxControlMomentNm,
    maxNavCovarianceTrace: maxFinite(
      trace.map((sample) =>
        sample.nav.has_covariance ? sample.nav.covariance_trace : null,
      ),
    ),
    maxInnovationNorm: maxFinite(
      trace.map((sample) =>
        sample.nav.has_filter_diagnostics ? sample.nav.innovation_norm : null,
      ),
    ),
    maxTickMs: maxFinite(trace.map((sample) => sample.tick_us / 1000)),
    // ── J-GNC-SURFACE-OUTPUTS — previously-hidden sim outputs ──────────
    maxThrustKn: maxFinite(
      samples.map((sample) =>
        sample.thrust == null ? null : sample.thrust / 1000,
      ),
    ),
    massConsumedKg,
    maxMassFlowKgS: maxFinite(samples.map((sample) => sample.mass_flow)),
    motorAnomalyTicks: samples.length > 0 ? motorAnomalyTicks : null,
    maxDragForceKn: maxFinite(
      samples.map((sample) =>
        sample.drag_force_n == null ? null : sample.drag_force_n / 1000,
      ),
    ),
    minAirDensityKgM3: minFinite(samples.map((sample) => sample.density)),
    minAirTemperatureK: minFinite(samples.map((sample) => sample.temperature)),
    minSpeedOfSoundMps: minFinite(
      samples.map((sample) => sample.speed_of_sound),
    ),
    maxTvcGimbalDeg,
    maxRcsPulseCount,
    maxClosingSpeedMps,
    maxInnovationChi2,
    maxNavRejections,
    maxLosFilterRejections,
  };
}

function formatResultValue(
  value: number | null,
  unit: string,
  decimals: number,
): string {
  if (value === null) return "—";
  const body = value.toFixed(decimals);
  return unit ? `${body} ${unit}` : body;
}

function formatResultDelta(
  reference: number | null,
  current: number | null,
  unit: string,
  decimals: number,
): string {
  if (reference === null || current === null) return "—";
  const diff = current - reference;
  const sign = diff > 0 ? "+" : "";
  const body = `${sign}${diff.toFixed(decimals)}`;
  return unit ? `${body} ${unit}` : body;
}

function formatEndStateValue(
  value: number | null | undefined,
  unit: string,
  decimals: number,
): string {
  return typeof value === "number" && Number.isFinite(value)
    ? `${value.toFixed(decimals)} ${unit}`
    : "—";
}

function buildRunEndStateCard(
  key: string,
  label: string,
  dataset: TelemetryDataset | null,
): RunEndStateCard | null {
  const event = dataset?.meta.impactEvent ?? null;
  if (event === null) return null;
  const time = formatEndStateValue(event.t_s, "s", 2);
  const worldAltitude =
    event.geodetic_altitude_hae_m ?? dataset?.meta.endWorldAltitudeM ?? null;
  const altitude = formatEndStateValue(
    worldAltitude ?? event.altitude_m,
    worldAltitude == null ? "m above launch" : "m HAE",
    1,
  );
  const suffix = [
    `t=${time}`,
    `${worldAltitude == null ? "Δh" : "HAE"}=${altitude}`,
  ];
  if (event.reason) suffix.push(event.reason);
  if (event.kind === "target_intercept") {
    return {
      key,
      label,
      title: t("gncLiveLab.endStateTarget"),
      detail: `${t("gncLiveLab.endStateTargetDetail")} · ${suffix.join(" · ")}`,
      kind: event.kind,
      state: "ok",
    };
  }
  if (event.kind === "ground_impact") {
    return {
      key,
      label,
      title: t("gncLiveLab.endStateGround"),
      detail: `${t("gncLiveLab.endStateGroundDetail")} · ${suffix.join(" · ")}`,
      kind: event.kind,
      state: "ok",
    };
  }
  if (event.kind === "failed") {
    const navigationFailed =
      event.reason?.startsWith("navigation_failed:") ?? false;
    return {
      key,
      label,
      title: t(
        navigationFailed
          ? "gncLiveLab.endStateNavigationFailed"
          : "gncLiveLab.endStateFailed",
      ),
      detail: `${t(
        navigationFailed
          ? "gncLiveLab.endStateNavigationFailedDetail"
          : "gncLiveLab.endStateFailedDetail",
      )} · ${suffix.join(" · ")}`,
      kind: event.kind,
      state: "danger",
    };
  }
  return {
    key,
    label,
    title: t("gncLiveLab.endStateHorizon"),
    detail: `${t("gncLiveLab.endStateHorizonDetail")} · ${suffix.join(" · ")}`,
    kind: event.kind,
    state: "warn",
  };
}

function resultState(
  spec: ResultMetricSpec,
  reference: number | null,
  current: number | null,
): ResultRow["state"] {
  if (reference === null || current === null) return "missing";
  if (!spec.lowerIsBetter) return "neutral";
  const tolerance = Math.max(Math.abs(reference) * 0.05, 0.0001);
  if (current > reference + tolerance) return "worse";
  if (current < reference - tolerance) return "better";
  return "neutral";
}

const referenceResults = computed<ResultSummary>(() =>
  summarizeResults(lab.referenceTrajectory),
);
const currentResults = computed<ResultSummary>(() =>
  summarizeResults(lab.currentTrajectory),
);

const resultRows = computed<ResultRow[]>(() =>
  RESULT_METRICS.map((spec) => {
    const reference = referenceResults.value[spec.key];
    const current = currentResults.value[spec.key];
    return {
      key: spec.key,
      group: t(spec.groupKey),
      label: t(spec.labelKey),
      reference: formatResultValue(reference, spec.unit, spec.decimals),
      current: formatResultValue(current, spec.unit, spec.decimals),
      delta: formatResultDelta(reference, current, spec.unit, spec.decimals),
      state: resultState(spec, reference, current),
    };
  }),
);

// ── J-ENV-MSIS Phase 5E — atmosphere sensitivity disclosure ───────────────
// When the gray reference and the cyan current run flew through DIFFERENT
// atmosphere profiles (the operator changed Stage 2.6 after generating the
// reference), the apogee / max-Q deltas above partly reflect ATMOSPHERE, not
// GNC. Disclose it + explain the physical direction (Rule #36 + #89 + #94).
// Reads the sealed per-run provenance forwarded by `mapRunResponse` — never
// re-derives the atmosphere client-side.
const atmosphereSensitivity = computed<AtmosphereSensitivityResult | null>(
  () => {
    const ref = lab.referenceTrajectory;
    const cur = lab.currentTrajectory;
    if (!ref || !cur) return null;
    return compareAtmospheres(
      {
        provenance: ref.meta.atmosphereProvenance ?? null,
        apogeeM: ref.meta.apogee_m,
        maxQPa: ref.meta.max_q_pa,
      },
      {
        provenance: cur.meta.atmosphereProvenance ?? null,
        apogeeM: cur.meta.apogee_m,
        maxQPa: cur.meta.max_q_pa,
      },
    );
  },
);

/** Short operator label for a profile id (ISA vs "MSIS <band>/<solar>"). */
function atmosphereProfileLabel(profileId: string): string {
  if (isIsaProfile(profileId)) return t("environmentAtmosphere.kpiChipIsa");
  const meta = ATMOSPHERE_PROFILE_META[profileId as AtmosphereProfileId];
  if (!meta) return profileId;
  if (
    atmosphereProfileUsesExactLegacyEvaluator(profileId as AtmosphereProfileId)
  ) {
    return t("environmentAtmosphere.kpiChipRajLegacy");
  }
  return `MSIS ${meta.latBand}/${meta.solar}`;
}

const atmosphereSensitivityBody = computed<string>(() => {
  const s = atmosphereSensitivity.value;
  if (!s) return "";
  const fmtDelta = (v: number | null, unit: string, decimals: number) =>
    v === null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(decimals)} ${unit}`;
  return t("gncLiveLab.atmoSensitivityBody", {
    ref: atmosphereProfileLabel(s.refProfileId),
    cur: atmosphereProfileLabel(s.curProfileId),
    dApogee: fmtDelta(
      s.deltaApogeeM === null ? null : s.deltaApogeeM / 1000,
      "km",
      2,
    ),
    dMaxQ: fmtDelta(
      s.deltaMaxQPa === null ? null : s.deltaMaxQPa / 1000,
      "kPa",
      1,
    ),
  });
});

const runEndStateCards = computed<RunEndStateCard[]>(() => {
  const cards = [
    buildRunEndStateCard(
      "reference",
      referenceDisplayLabel.value,
      lab.referenceTrajectory,
    ),
    buildRunEndStateCard(
      "current",
      t("gncLiveLab.legendCurrent"),
      lab.currentTrajectory,
    ),
  ];
  return cards.filter((card): card is RunEndStateCard => card !== null);
});

async function drawMain(): Promise<void> {
  if (!chartDefinitionVisible(CHART_DEFINITIONS[0]!)) return;
  if (!plotEl.value) return;
  // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08) — purge ONLY when
  // there is genuinely nothing to draw (bothEmpty). The previous
  // condition also purged on any errorMessage, which clobbered the
  // still-valid reference trajectory the moment the CURRENT run
  // errored (the founding F30-adjacent UX failure: a 422 on the
  // operator's draft hid the naked-flight reference they were
  // comparing against). The error banner above the chart already
  // discloses the failure (Rule #13 + the new `formatRunError`
  // helper); the chart must keep showing what survived (Rule #36 —
  // never hide good data behind a transient error).
  if (plotDataEmpty.value) {
    purgePlotHost(plotEl.value);
    return;
  }
  const P = await ensurePlotly();
  await P.react(plotEl.value, buildTraces(), buildLayout(), {
    responsive: true,
    displayModeBar: false,
  });
}

function missionReferenceChannelLayout(): Partial<PlotlyTypes.Layout> {
  const layout = miniLayout(
    activeMissionReferenceTab.value.unit,
    hostPlotHeight(missionReferenceChannelEl.value, 430, 320),
  );
  layout.margin = { t: 48, r: 18, b: 44, l: 64 };
  layout.showlegend = true;
  layout.legend = {
    orientation: "h",
    x: 0,
    y: 1.1,
    font: {
      family: "JetBrains Mono, ui-monospace",
      size: 10,
      color: PALETTE.text,
    },
  };
  return layout;
}

function missionReferenceActualFlightPath(): {
  t: number[];
  v: number[];
} {
  const result = { t: [] as number[], v: [] as number[] };
  const current = lab.currentTrajectory;
  for (const sample of current ? plotTelemetrySamples(current) : []) {
    const velocity = sample.vel_ned;
    if (
      !velocity ||
      velocity.length !== 3 ||
      !velocity.every((value) => Number.isFinite(value))
    ) {
      continue;
    }
    result.t.push(sample.t);
    result.v.push(
      Math.atan2(-velocity[2], Math.hypot(velocity[0], velocity[1])) *
        (180 / Math.PI),
    );
  }
  return result;
}

function missionReferenceActualVerticalSpeed(): {
  t: number[];
  v: number[];
} {
  const result = { t: [] as number[], v: [] as number[] };
  const current = lab.currentTrajectory;
  for (const sample of current ? plotTelemetrySamples(current) : []) {
    const velocity = sample.vel_ned;
    if (!velocity || velocity.length !== 3 || !Number.isFinite(velocity[2])) {
      continue;
    }
    result.t.push(sample.t);
    result.v.push(velocity[2]);
  }
  return result;
}

function missionReferenceLineTrace(
  x: number[],
  y: number[],
  name: string,
  line: Record<string, unknown>,
  unit: string,
): PlotlyTypes.Data {
  return {
    x,
    y,
    type: "scatter",
    mode: "lines",
    line,
    name,
    hovertemplate: `%{x:.3f}s · %{y:.4f} ${unit}<extra>${name}</extra>`,
  } as unknown as PlotlyTypes.Data;
}

function buildMissionReferenceChannelTraces(): PlotlyTypes.Data[] {
  const reference = lab.missionReference;
  if (!reference) return [];
  const channel = activeMissionReferenceChannelId.value;
  const traces: PlotlyTypes.Data[] = [];
  const missionPath = plotMissionPath(reference.path);
  const missionAttitude = plotMissionAttitude(reference.attitude);
  const refPathTimes = missionPath.map((sample) => sample.timeS);
  const refAttitudeTimes = missionAttitude.map((sample) => sample.timeS);
  const current = lab.currentTrajectory;
  const currentSamples = current ? plotTelemetrySamples(current) : [];
  const currentTimes = currentSamples.map((sample) => sample.t);
  const currentHorizontal = current ? trajectoryXY(current) : null;
  const currentSpatial = current ? finiteTrajectoryXYZ(current) : null;
  const add = (
    x: number[],
    y: number[],
    name: string,
    line: Record<string, unknown>,
    unit = activeMissionReferenceTab.value.unit,
  ) => {
    if (x.length === 0 || y.length === 0) return;
    traces.push(missionReferenceLineTrace(x, y, name, line, unit));
  };

  if (channel === "tetac_tetam") {
    add(
      refAttitudeTimes,
      missionAttitude.map((sample) => sample.pitchDeg),
      t("gncLiveLab.missionReference.pitch"),
      missionReferenceLine(2),
    );
    add(
      refPathTimes,
      missionPath.map((sample) => sample.bodyPitchDeg),
      t("gncLiveLab.missionReference.realizedPitch"),
      referenceLine(1.75),
    );
    if (current) {
      const actual = attSeries(current, "pitch");
      add(actual.t, actual.v, t("gncLiveLab.missionReference.actualPitch"), {
        color: PALETTE.accent,
        width: 1.75,
      });
      const runtimeRows = plotTraceSamples(current).filter(
        (sample) =>
          sample.guidance.frg_reference?.has_attitude_reference === true,
      );
      const degrees = (value: number) => value * (180 / Math.PI);
      add(
        runtimeRows.map((sample) => sample.t),
        runtimeRows.map((sample) =>
          degrees(sample.guidance.frg_reference!.pitch_table_rad),
        ),
        "runtime tetac",
        { color: "#f2cf70", width: 2, dash: "dot" },
      );
      add(
        runtimeRows.map((sample) => sample.t),
        runtimeRows.map((sample) =>
          degrees(sample.guidance.frg_reference!.pitch_effective_cmd_rad),
        ),
        "effective pitch cmd",
        { color: "#ff8f70", width: 1.8 },
      );
    }
  } else if (channel === "psic_psim") {
    add(
      refAttitudeTimes,
      missionAttitude.map((sample) => sample.bearingDeg),
      t("gncLiveLab.missionReference.bearing"),
      missionReferenceLine(2),
    );
    add(
      refPathTimes,
      missionPath.map((sample) => sample.bodyHeadingDeg),
      t("gncLiveLab.missionReference.realizedHeading"),
      referenceLine(1.75),
    );
    if (current) {
      const actual = attSeries(current, "yaw");
      add(actual.t, actual.v, t("gncLiveLab.missionReference.actualBearing"), {
        color: PALETTE.accent,
        width: 1.75,
      });
      const runtimeRows = plotTraceSamples(current).filter(
        (sample) =>
          sample.guidance.frg_reference?.has_attitude_reference === true,
      );
      const degrees = (value: number) => value * (180 / Math.PI);
      add(
        runtimeRows.map((sample) => sample.t),
        runtimeRows.map((sample) =>
          degrees(sample.guidance.frg_reference!.bearing_table_rad),
        ),
        "runtime psic",
        { color: "#b4a7d6", width: 2, dash: "dot" },
      );
      add(
        runtimeRows.map((sample) => sample.t),
        runtimeRows.map((sample) =>
          degrees(sample.guidance.frg_reference!.bearing_effective_cmd_rad),
        ),
        "effective bearing cmd",
        { color: "#9d8dcc", width: 1.8 },
      );
    }
  } else if (channel === "gamac_gamam") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.flightPathAngleDeg),
      t("gncLiveLab.missionReference.realizedFlightPathAngle"),
      missionReferenceLine(2),
    );
    const actual = missionReferenceActualFlightPath();
    add(
      actual.t,
      actual.v,
      t("gncLiveLab.missionReference.actualFlightPathAngle"),
      { color: PALETTE.accent, width: 1.75 },
    );
  } else if (channel === "range") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.horizontalRangeM / 1000),
      t("gncLiveLab.missionReference.range"),
      missionReferenceLine(2),
      "km",
    );
    if (currentHorizontal) {
      add(
        currentHorizontal.timeS,
        currentHorizontal.rangeKm,
        t("gncLiveLab.missionReference.actualRange"),
        { color: PALETTE.accent, width: 1.75 },
        "km",
      );
    }
  } else if (channel === "altitude") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.altitudeM / 1000),
      t("gncLiveLab.missionReference.altitude"),
      missionReferenceLine(2),
      "km",
    );
    if (current) {
      add(
        currentTimes,
        currentSamples.map((sample) => sample.alt / 1000),
        t("gncLiveLab.missionReference.actualAltitude"),
        { color: PALETTE.accent, width: 1.75 },
        "km",
      );
    }
  } else if (channel === "speed_vm") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.totalSpeedMps),
      t("gncLiveLab.missionReference.speed"),
      missionReferenceLine(2),
      "m/s",
    );
    if (current) {
      add(
        currentTimes,
        currentSamples.map((sample) => sample.speed),
        t("gncLiveLab.missionReference.actualSpeed"),
        { color: PALETTE.accent, width: 1.75 },
        "m/s",
      );
    }
  } else if (channel === "position_x") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.northM / 1000),
      t("gncLiveLab.missionReference.northPosition"),
      missionReferenceLine(2),
      "km N",
    );
    if (currentSpatial) {
      add(
        currentSpatial.timeS,
        currentSpatial.north,
        t("gncLiveLab.missionReference.actualNorth"),
        { color: PALETTE.accent, width: 1.75 },
        "km N",
      );
    }
  } else if (channel === "position_y") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.eastM / 1000),
      t("gncLiveLab.missionReference.eastPosition"),
      missionReferenceLine(2),
      "km E",
    );
    if (currentSpatial) {
      add(
        currentSpatial.timeS,
        currentSpatial.east,
        t("gncLiveLab.missionReference.actualEast"),
        { color: PALETTE.accent, width: 1.75 },
        "km E",
      );
    }
  } else if (channel === "position_z") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.downM / 1000),
      t("gncLiveLab.missionReference.downPosition"),
      missionReferenceLine(2),
      "km D",
    );
    if (currentSpatial) {
      add(
        currentSpatial.timeS,
        currentSpatial.up.map((valueKm) => -valueKm),
        t("gncLiveLab.missionReference.actualDown"),
        { color: PALETTE.accent, width: 1.75 },
        "km D",
      );
    }
  } else if (channel === "vertical_speed_vz") {
    add(
      refPathTimes,
      missionPath.map((sample) => sample.velocityDownMps),
      t("gncLiveLab.missionReference.verticalSpeed"),
      missionReferenceLine(2),
      "m/s D",
    );
    const actual = missionReferenceActualVerticalSpeed();
    add(
      actual.t,
      actual.v,
      t("gncLiveLab.missionReference.actualVerticalSpeed"),
      { color: PALETTE.accent, width: 1.75 },
      "m/s D",
    );
  }
  return traces;
}

async function drawMissionReferenceChannel(): Promise<void> {
  if (!chartPageVisible("reference")) return;
  if (!missionReferenceChannelEl.value) return;
  const P = await ensurePlotly();
  await P.react(
    missionReferenceChannelEl.value,
    buildMissionReferenceChannelTraces(),
    missionReferenceChannelLayout(),
    { responsive: true, displayModeBar: false },
  );
}

function runtimeThreeRowLayout(
  host: HTMLDivElement | null,
  labels: readonly [string, string, string, ...string[]],
): Partial<PlotlyTypes.Layout> {
  return {
    ...plotSurfaceLayout(),
    autosize: true,
    margin: { t: 34, r: 12, b: 34, l: 62 },
    showlegend: true,
    height: hostPlotHeight(host, 430, 300),
    legend: {
      orientation: "h",
      x: 0,
      y: 1.08,
      font: {
        family: "JetBrains Mono, ui-monospace",
        size: 9,
        color: PALETTE.text,
      },
    },
    xaxis: {
      ...baseAxis,
      title: { text: "t (s)", font: baseAxis.titlefont },
    },
    yaxis: {
      ...baseAxis,
      domain: [0.7, 1],
      title: { text: labels[0], font: baseAxis.titlefont },
    },
    yaxis2: {
      ...baseAxis,
      domain: [0.35, 0.65],
      title: { text: labels[1], font: baseAxis.titlefont },
    },
    yaxis3: {
      ...baseAxis,
      domain: [0, 0.3],
      title: { text: labels[2], font: baseAxis.titlefont },
    },
  } as Partial<PlotlyTypes.Layout>;
}

async function drawMissionRuntimeLateral(): Promise<void> {
  if (!chartPageVisible("reference")) return;
  if (!missionRuntimeLateralEl.value) return;
  const P = await ensurePlotly();
  const rows = lab.currentTrajectory
    ? plotTraceSamples(lab.currentTrajectory).filter(
        (sample) =>
          sample.guidance.frg_reference?.has_lateral_reference === true,
      )
    : [];
  const layout = runtimeThreeRowLayout(missionRuntimeLateralEl.value, [
    "cross-track z (m)",
    "cross-track vz (m/s)",
    "command (g)",
  ]);
  if (rows.length === 0) {
    await P.react(missionRuntimeLateralEl.value, [], layout, {
      responsive: true,
      displayModeBar: false,
    });
    return;
  }
  const times = rows.map((sample) => sample.t);
  const value = (sample: (typeof rows)[number]) =>
    sample.guidance.frg_reference!;
  const traces: PlotlyTypes.Data[] = [
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_pos_cmd_m),
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.nominal, width: 2 },
      yaxis: "y",
      name: "z command",
      hovertemplate: "%{x:.3f}s · %{y:.4f} m<extra>zm table command</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_pos_measured_m),
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.accent, width: 1.7 },
      yaxis: "y",
      name: "z measured",
      hovertemplate:
        "%{x:.3f}s · %{y:.4f} m<extra>measured cross-track</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_pos_error_m),
      type: "scatter",
      mode: "lines",
      line: { color: "#ff8f70", width: 1.4, dash: "dot" },
      yaxis: "y",
      name: "z error",
      hovertemplate: "%{x:.3f}s · %{y:.4f} m<extra>command − measured</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_vel_cmd_mps),
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.nominal, width: 2 },
      yaxis: "y2",
      name: "vz command",
      hovertemplate:
        "%{x:.3f}s · %{y:.4f} m/s<extra>zm velocity command</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_vel_measured_mps),
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.accent, width: 1.7 },
      yaxis: "y2",
      name: "vz measured",
      hovertemplate:
        "%{x:.3f}s · %{y:.4f} m/s<extra>measured cross-track velocity</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_vel_error_mps),
      type: "scatter",
      mode: "lines",
      line: { color: "#ff8f70", width: 1.4, dash: "dot" },
      yaxis: "y2",
      name: "vz error",
      hovertemplate:
        "%{x:.3f}s · %{y:.4f} m/s<extra>command − measured</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_accel_cmd_g),
      type: "scatter",
      mode: "lines",
      line: { color: "#d6a5d6", width: 2 },
      yaxis: "y3",
      name: "ayc",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f} g<extra>applied lateral acceleration command</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).lateral_limit_g),
      type: "scatter",
      mode: "lines",
      line: { color: "#9ba873", width: 1.4, dash: "dash" },
      yaxis: "y3",
      name: "ayc limit",
      hovertemplate: "%{x:.3f}s · %{y:.5f} g<extra>scheduled limit</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).accel_feedback_yaw_g),
      type: "scatter",
      mode: "lines",
      line: { color: "#f0a66b", width: 1.5, dash: "dot" },
      yaxis: "y3",
      name: "yaw accel feedback",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f} g<extra>filtered measured-load feedback</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => value(sample).control_input_cmd[1] ?? 0),
      type: "scatter",
      mode: "lines",
      line: { color: "#ffffff", width: 1.5 },
      yaxis: "y3",
      name: "final yaw input",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f} g<extra>−ayc − feedback entering control</extra>",
    } as unknown as PlotlyTypes.Data,
  ];
  await P.react(missionRuntimeLateralEl.value, traces, layout, {
    responsive: true,
    displayModeBar: false,
  });
}

async function drawMissionRuntimeControl(): Promise<void> {
  if (!chartPageVisible("reference")) return;
  if (!missionRuntimeControlEl.value) return;
  const P = await ensurePlotly();
  const rows = lab.currentTrajectory
    ? plotTraceSamples(lab.currentTrajectory).filter(
        (sample) => sample.guidance.frg_reference != null,
      )
    : [];
  const layout = runtimeThreeRowLayout(missionRuntimeControlEl.value, [
    "active gains",
    "virtual fins (°)",
    "tracking error (°)",
    "accel feedback (g)",
    "causal control pressure / regime",
  ]);
  layout.height = hostPlotHeight(missionRuntimeControlEl.value, 650, 500);
  layout.yaxis = { ...layout.yaxis, domain: [0.82, 1] };
  layout.yaxis2 = { ...layout.yaxis2, domain: [0.62, 0.78] };
  layout.yaxis3 = { ...layout.yaxis3, domain: [0.42, 0.58] };
  layout.yaxis4 = {
    ...baseAxis,
    domain: [0.22, 0.38],
    title: { text: "accel feedback (g)", font: baseAxis.titlefont },
  };
  layout.yaxis5 = {
    ...baseAxis,
    domain: [0, 0.16],
    title: {
      text: "effective control pressure (Pa-equivalent)",
      font: baseAxis.titlefont,
    },
  };
  layout.yaxis6 = {
    ...baseAxis,
    domain: [0, 0.16],
    overlaying: "y5",
    side: "right",
    range: [-0.25, 6.25],
    dtick: 1,
    title: { text: "regime", font: baseAxis.titlefont },
  };
  if (rows.length === 0) {
    await P.react(missionRuntimeControlEl.value, [], layout, {
      responsive: true,
      displayModeBar: false,
    });
    return;
  }
  const times = rows.map((sample) => sample.t);
  const ref = (sample: (typeof rows)[number]) => sample.guidance.frg_reference!;
  const radiansToDegrees = (value: number) => value * (180 / Math.PI);
  const rateAxisConvention = ref(rows[0]!).rate_axis_convention;
  const rateAxisLabel =
    rateAxisConvention === 0
      ? "Rate axes: canonical pitch=body-Y · yaw=body-Z"
      : "Rate axes: LEGACY replay pitch=Wz · yaw=Wy";
  const yawCommandConventions = Array.from(
    new Set(rows.map((sample) => ref(sample).yaw_command_axis_convention)),
  );
  const yawCommandFrameLabel =
    yawCommandConventions.length === 1 && yawCommandConventions[0] === 1
      ? "Acceleration yaw command: legacy FUR +left → converted to modern FRD"
      : yawCommandConventions.length === 1
        ? "Acceleration yaw command: canonical modern FRD +right"
        : "Acceleration yaw command: phase-dependent frame conversion";
  const angularRateReferences = Array.from(
    new Set(rows.map((sample) => ref(sample).angular_rate_reference)),
  );
  const angularRateReferenceLabel =
    angularRateReferences.length === 1 && angularRateReferences[0] === 1
      ? "Rate reference: body relative to inertial (launch Earth rate added)"
      : angularRateReferences.length === 1
        ? "Rate reference: body relative to launch-fixed local"
        : "Rate reference: phase-dependent";
  const rollAttitudeReferences = Array.from(
    new Set(rows.map((sample) => ref(sample).roll_attitude_reference ?? 0)),
  );
  const rollAttitudeReferenceLabel =
    rollAttitudeReferences.length === 1 && rollAttitudeReferences[0] === 1
      ? "Roll-angle reference: launch inertial (Earth rotation included)"
      : rollAttitudeReferences.length === 1
        ? "Roll-angle reference: launch-fixed local"
        : "Roll-angle reference: phase-dependent";
  const latestControlBankAngleRad =
    [...rows]
      .reverse()
      .map((sample) => ref(sample).control_bank_angle_rad)
      .find((value) => Number.isFinite(value)) ?? null;
  const controlBankAngleLabel =
    latestControlBankAngleRad === null
      ? "Control bank: unavailable · runtime trace"
      : `Control bank: ${radiansToDegrees(latestControlBankAngleRad).toFixed(4)}° · runtime trace`;
  const pressureCoordinateSemantics = Array.from(
    new Set(rows.map((sample) => ref(sample).pressure_coordinate_semantics)),
  );
  const pressureCoordinateLabel =
    pressureCoordinateSemantics.length === 1 &&
    pressureCoordinateSemantics[0] === 1
      ? "Pressure coordinate: recovered Raj controller coordinate"
      : pressureCoordinateSemantics.length === 1
        ? "Pressure coordinate: physical dynamic pressure qbar"
        : "Pressure coordinate: phase/data-dependent";
  // The gain-surface Mach axis is a MEANING contract: the axis numbers read
  // identically as physical Mach or as Vm/330, so the run must say which one
  // it indexed by (Rule #36). Reading it wrong cost 92.7% on the terminal
  // inner rate gain before the catalog declared it.
  const surfaceMachCoordinates = Array.from(
    new Set(rows.map((sample) => ref(sample).surface_mach_coordinate)),
  );
  const surfaceMachLabel =
    surfaceMachCoordinates.length !== 1
      ? "Gain-surface Mach axis: phase/data-dependent"
      : surfaceMachCoordinates[0] === 1
        ? "Gain-surface Mach axis: recovered Raj v4 Vm/330 (not physical Mach)"
        : "Gain-surface Mach axis: physical Mach";
  // v4 gates the two inner-rate axes independently, so a single "on" would
  // misreport the executed law on any phase where they differ.
  const innerRatePitch = Array.from(
    new Set(rows.map((sample) => ref(sample).inner_rate_pitch_enabled)),
  );
  const innerRateYaw = Array.from(
    new Set(rows.map((sample) => ref(sample).inner_rate_yaw_enabled)),
  );
  const axisState = (values: (boolean | undefined)[]): string =>
    values.length !== 1 ? "phase-dependent" : values[0] ? "on" : "off";
  const innerRateLabel =
    `Inner-rate integrator: pitch ${axisState(innerRatePitch)}` +
    `, yaw ${axisState(innerRateYaw)}`;
  const pitchRateFeedbackModes = Array.from(
    new Set(rows.map((sample) => ref(sample).pitch_rate_feedback_mode)),
  );
  const pitchRateFeedbackLabel =
    pitchRateFeedbackModes.length === 1 && pitchRateFeedbackModes[0] === 1
      ? "Pitch feedback: α̇ = body rate + gravity path turn"
      : pitchRateFeedbackModes.length === 1
        ? "Pitch feedback: raw body rate"
        : "Pitch feedback: phase-dependent";
  const accelFeedbackOutputSemantics = Array.from(
    new Set(rows.map((sample) => ref(sample).accel_feedback_output_semantics)),
  );
  const accelFeedbackTimingLabel =
    accelFeedbackOutputSemantics.length === 1 &&
    accelFeedbackOutputSemantics[0] === 2
      ? "Acceleration feedback: latched plant[n−1] sample → EMA → command[n]"
      : accelFeedbackOutputSemantics.length === 1 &&
          accelFeedbackOutputSemantics[0] === 1
        ? "Acceleration feedback: previous EMA boundary → current command"
        : accelFeedbackOutputSemantics.length === 1
          ? "Acceleration feedback: current sensor boundary → current command"
          : "Acceleration feedback timing: phase-dependent";
  const pitchSigns = Array.from(
    new Set(rows.map((sample) => ref(sample).pitch_control_sign)),
  );
  const yawSigns = Array.from(
    new Set(rows.map((sample) => ref(sample).yaw_control_sign)),
  );
  const pitchYawSignLabel =
    pitchSigns.length === 1 && yawSigns.length === 1
      ? `Moment signs: pitch ${pitchSigns[0]! > 0 ? "+1" : "−1"} · yaw ${yawSigns[0]! > 0 ? "+1" : "−1"} · stage aero-derived`
      : "Moment signs: stage-dependent · aero-derived";
  const terminalYawLaws = Array.from(
    new Set(rows.map((sample) => ref(sample).terminal_yaw_law)),
  );
  const terminalYawLawLabel =
    terminalYawLaws.length === 1 && terminalYawLaws[0] === 1
      ? "Terminal yaw: independent LOS-rate"
      : terminalYawLaws.length === 1
        ? "Terminal yaw: proportional navigation"
        : "Terminal yaw: phase/data-dependent";
  const pitchGateBlockedSamples = rows.filter(
    (sample) => ref(sample).terminal_pitch_gate_blocked,
  ).length;
  const yawGateBlockedSamples = rows.filter(
    (sample) => ref(sample).terminal_yaw_gate_blocked,
  ).length;
  const terminalGeometryLabel =
    `Terminal geometry gates: pitch ${pitchGateBlockedSamples}/${rows.length}` +
    ` · yaw ${yawGateBlockedSamples}/${rows.length}`;
  layout.annotations = [
    ...((layout.annotations ?? []) as Partial<PlotlyTypes.Annotations>[]),
    {
      xref: "paper",
      yref: "paper",
      x: 1,
      y: 1.035,
      xanchor: "right",
      yanchor: "bottom",
      showarrow: false,
      text:
        `${rateAxisLabel}<br>${angularRateReferenceLabel}<br>${rollAttitudeReferenceLabel}<br>` +
        `${controlBankAngleLabel}<br>${yawCommandFrameLabel}<br>` +
        `${pitchRateFeedbackLabel}<br>${accelFeedbackTimingLabel}<br>${pressureCoordinateLabel}<br>` +
        `${surfaceMachLabel}<br>${innerRateLabel}<br>` +
        `${terminalYawLawLabel}<br>${terminalGeometryLabel}`,
      font: {
        color: rateAxisConvention === 0 ? "#9ba873" : "#ff8f70",
        size: 11,
      },
    } as Partial<PlotlyTypes.Annotations>,
    {
      xref: "paper",
      yref: "paper",
      x: 0,
      y: 1.035,
      xanchor: "left",
      yanchor: "bottom",
      showarrow: false,
      text: pitchYawSignLabel,
      font: { color: "#9ba873", size: 11 },
    } as Partial<PlotlyTypes.Annotations>,
  ];
  const gainNames = ["K_att", "K_rate", "K_int", "K_roll"] as const;
  const gainColors = [PALETTE.nominal, PALETTE.accent, "#d6a5d6", "#9ba873"];
  const traces: PlotlyTypes.Data[] = gainNames.map(
    (name, index) =>
      ({
        x: times,
        y: rows.map((sample) => ref(sample).active_gains[index] ?? 0),
        type: "scatter",
        mode: "lines",
        line: { color: gainColors[index], width: 1.6 },
        yaxis: "y",
        name,
        hovertemplate: `%{x:.3f}s · %{y:.7g}<extra>${name}</extra>`,
      }) as unknown as PlotlyTypes.Data,
  );
  const yawGainSpecs = [
    [
      "K_att yaw",
      (sample: (typeof rows)[number]) => ref(sample).yaw_gain_att,
      PALETTE.nominal,
    ],
    [
      "K_rate yaw",
      (sample: (typeof rows)[number]) => ref(sample).yaw_gain_rate,
      PALETTE.accent,
    ],
    [
      "K_int yaw",
      (sample: (typeof rows)[number]) => ref(sample).yaw_gain_int,
      "#d6a5d6",
    ],
  ] as const;
  for (const [name, value, color] of yawGainSpecs) {
    traces.push({
      x: times,
      y: rows.map(value),
      type: "scatter",
      mode: "lines",
      line: { color, width: 1.3, dash: "dash" },
      yaxis: "y",
      name,
      hovertemplate: `%{x:.3f}s · %{y:.7g}<extra>${name} · executed yaw equation</extra>`,
    } as unknown as PlotlyTypes.Data);
  }
  const finNames = ["pitch fin", "yaw fin", "roll fin"] as const;
  const finColors = ["#ff8f70", "#b4a7d6", "#c4a3a3"];
  for (let index = 0; index < finNames.length; index += 1) {
    traces.push({
      x: times,
      y: rows.map((sample) =>
        radiansToDegrees(ref(sample).virtual_fin_cmd[index] ?? 0),
      ),
      type: "scatter",
      mode: "lines",
      line: { color: finColors[index], width: 1.7 },
      yaxis: "y2",
      name: finNames[index],
      hovertemplate: `%{x:.3f}s · %{y:.4f}°<extra>${finNames[index]}</extra>`,
    } as unknown as PlotlyTypes.Data);
  }
  traces.push(
    {
      x: times,
      y: rows.map((sample) =>
        radiansToDegrees(ref(sample).yaw_output_pre_rotation_rad),
      ),
      type: "scatter",
      mode: "lines",
      line: { color: "#ffffff", width: 1.3, dash: "dot" },
      yaxis: "y2",
      name: "yaw equation output",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f}°<extra>pre-bank/pre-allocation yaw output</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) =>
        radiansToDegrees(ref(sample).yaw_equation_sum_rad),
      ),
      type: "scatter",
      mode: "lines",
      line: { color: "#f0a66b", width: 1.1, dash: "dashdot" },
      yaxis: "y2",
      name: "yaw equation sum",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f}°<extra>integrator + attitude − rate − inner integrator</extra>",
    } as unknown as PlotlyTypes.Data,
  );
  traces.push(
    {
      x: times,
      y: rows.map((sample) =>
        radiansToDegrees(ref(sample).pitch_error_raw_rad),
      ),
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.nominal, width: 1.6, dash: "dot" },
      yaxis: "y3",
      name: "pitch error raw",
      hovertemplate: "%{x:.3f}s · %{y:.4f}°<extra>raw pitch error</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) =>
        radiansToDegrees(ref(sample).pitch_error_applied_rad),
      ),
      type: "scatter",
      mode: "lines",
      line: { color: "#ff8f70", width: 1.8 },
      yaxis: "y3",
      name: "pitch error applied",
      hovertemplate:
        "%{x:.3f}s · %{y:.4f}°<extra>error after launch ramp</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => radiansToDegrees(ref(sample).bearing_error_rad)),
      type: "scatter",
      mode: "lines",
      line: { color: "#b4a7d6", width: 1.8 },
      yaxis: "y3",
      name: "bearing error",
      hovertemplate: "%{x:.3f}s · %{y:.4f}°<extra>bearing error</extra>",
    } as unknown as PlotlyTypes.Data,
  );
  traces.push(
    {
      x: times,
      y: rows.map((sample) => ref(sample).effective_qbar_pa),
      type: "scatter",
      mode: "lines",
      line: { color: "#9ba873", width: 1.8 },
      yaxis: "y5",
      name: "effective control pressure",
      customdata: rows.map((sample) =>
        ref(sample).pressure_coordinate_semantics === 1
          ? "recovered Raj coordinate"
          : "physical dynamic pressure qbar",
      ),
      hovertemplate:
        "%{x:.3f}s · %{y:.3f} Pa-equivalent<extra>%{customdata} after causal floor</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) =>
        ref(sample).has_guidance_qbar_sample
          ? ref(sample).guidance_qbar_pa
          : Number.NaN,
      ),
      type: "scatter",
      mode: "lines",
      line: { color: "#7cc9c4", width: 1.5, dash: "dot" },
      yaxis: "y5",
      name: "guidance pressure sample",
      customdata: rows.map((sample) =>
        ref(sample).guidance_qbar_sample_boundary === 1
          ? "previous scheduler tick q[n−1]"
          : "current scheduler tick q[n]",
      ),
      hovertemplate:
        "%{x:.3f}s · %{y:.3f} Pa-equivalent<extra>%{customdata} consumed by guidance</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => ref(sample).pressure_regime),
      type: "scatter",
      mode: "lines",
      line: { color: "#f0c36e", width: 1.5, shape: "hv" },
      yaxis: "y6",
      name: "pressure regime",
      customdata: rows.map((sample) =>
        ref(sample).launch_gate_held ? "launch hold" : "armed",
      ),
      hovertemplate: "%{x:.3f}s · regime %{y:.0f}<extra>%{customdata}</extra>",
    } as unknown as PlotlyTypes.Data,
  );
  traces.push(
    {
      x: times,
      y: rows.map((sample) => ref(sample).accel_feedback_pitch_g),
      type: "scatter",
      mode: "lines",
      line: { color: "#ff8f70", width: 1.7 },
      yaxis: "y4",
      name: "pitch accel feedback",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f} g<extra>filtered pitch-plane load feedback</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => ref(sample).accel_feedback_yaw_g),
      type: "scatter",
      mode: "lines",
      line: { color: "#b4a7d6", width: 1.7 },
      yaxis: "y4",
      name: "yaw accel feedback",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f} g<extra>filtered yaw-plane load feedback</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => ref(sample).terminal_pitch_limit_g),
      type: "scatter",
      mode: "lines",
      line: { color: "#ff8f70", width: 1.2, dash: "dot" },
      yaxis: "y4",
      name: "terminal pitch limit",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f} g<extra>active q̄/history pitch authority</extra>",
    } as unknown as PlotlyTypes.Data,
    {
      x: times,
      y: rows.map((sample) => ref(sample).terminal_yaw_limit_g),
      type: "scatter",
      mode: "lines",
      line: { color: "#b4a7d6", width: 1.2, dash: "dot" },
      yaxis: "y4",
      name: "terminal yaw limit",
      hovertemplate:
        "%{x:.3f}s · %{y:.5f} g<extra>active q̄/history yaw authority</extra>",
    } as unknown as PlotlyTypes.Data,
  );
  await P.react(missionRuntimeControlEl.value, traces, layout, {
    responsive: true,
    displayModeBar: false,
  });
}

async function drawOmega(): Promise<void> {
  if (!chartPagesVisible("overview", "gnc")) return;
  if (!omegaEl.value) return;
  const P = await ensurePlotly();
  // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — purge only when both are
  // gone (see drawMain for the full rationale on why
  // `errorMessage` no longer hides surviving data).
  if (bothEmpty.value) {
    purgePlotHost(omegaEl.value);
    return;
  }
  // 3 axes × (ref + cur) = up to 6 traces. Skip per-axis when the
  // wire didn't carry omega_body (mock generator, legacy fixtures).
  const traces: PlotlyTypes.Data[] = [];
  const labels = ["roll (°/s)", "pitch (°/s)", "yaw (°/s)"] as const;
  for (let axis = 0; axis < 3; axis++) {
    traces.push(
      ...pairedTraces(
        (d) => omegaSeries(d, axis as 0 | 1 | 2),
        `ref ${labels[axis]!.split(" ")[0]}`,
        `cur ${labels[axis]!.split(" ")[0]}`,
        OMEGA_COLORS[axis],
      ),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      omegaEl.value,
      "ω body (°/s)",
      hostPlotHeight(omegaEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    omegaEl.value,
    traces,
    miniLayout("ω body (°/s)", hostPlotHeight(omegaEl.value, 160, 72)),
    {
      responsive: true,
      displayModeBar: false,
    },
  );
}

async function drawFins(): Promise<void> {
  if (!chartPagesVisible("overview", "gnc")) return;
  if (!finEl.value) return;
  const P = await ensurePlotly();
  const n = finCount.value;
  // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — purge only when both are
  // gone OR when there are no fins to render (see drawMain).
  if (bothEmpty.value) {
    purgePlotHost(finEl.value);
    return;
  }
  if (n === 0) {
    await drawNoSeries(
      P,
      finEl.value,
      "fin δ (°)",
      hostPlotHeight(finEl.value, 160, 72),
    );
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  // Same accent for every fin — operator cares about activity shape
  // + relative magnitude. A 4-fin block paints 4 cyan lines + 4
  // grey dashed (reference) overlays.
  for (let i = 0; i < n; i++) {
    traces.push(
      ...pairedTraces((d) => finSeries(d, i), `ref δ${i + 1}`, `cur δ${i + 1}`),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      finEl.value,
      `fin δ (°, ${n}-fin)`,
      hostPlotHeight(finEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    finEl.value,
    traces,
    miniLayout(`fin δ (°, ${n}-fin)`, hostPlotHeight(finEl.value, 160, 72)),
    {
      responsive: true,
      displayModeBar: false,
    },
  );
}

async function draw3dTrajectory(): Promise<void> {
  if (!chartPageVisible("trajectory")) return;
  if (!trajEl3d.value) return;
  const P = await ensurePlotly();
  // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — purge only when both are
  // gone (see drawMain for the full rationale).
  if (bothEmpty.value && lab.missionReference === null) {
    purgePlotHost(trajEl3d.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  if (lab.missionReference) {
    const missionPath = plotMissionPath(lab.missionReference.path);
    traces.push({
      x: missionPath.map((sample) => sample.eastM / 1000),
      y: missionPath.map((sample) => sample.northM / 1000),
      z: missionPath.map((sample) => -sample.downM / 1000),
      type: "scatter3d",
      mode: "lines",
      line: { color: PALETTE.nominal, width: 4, dash: "dash" },
      customdata: missionPath.map((sample) => sample.timeS),
      hovertemplate: `E %{x:.3f} km · N %{y:.3f} km · Up %{z:.3f} km · t=%{customdata:.2f}s<extra>${lab.missionReference.label}</extra>`,
      name: lab.missionReference.label,
    } as unknown as PlotlyTypes.Data);
  }
  if (lab.referenceTrajectory) {
    const { east, north, up, timeS } = finiteTrajectoryXYZ(
      lab.referenceTrajectory,
    );
    if (east.length > 0) {
      traces.push({
        x: east,
        y: north,
        z: up,
        type: "scatter3d",
        mode: "lines",
        line: referenceLine(3),
        customdata: timeS,
        meta: { cursorDataset: "reference" },
        hovertemplate:
          "E %{x:.1f} km · N %{y:.1f} km · Up %{z:.1f} km<extra></extra>",
        name: referenceDisplayLabel.value,
      } as unknown as PlotlyTypes.Data);
    }
  }
  if (lab.currentTrajectory) {
    const { east, north, up, timeS } = finiteTrajectoryXYZ(
      lab.currentTrajectory,
    );
    if (east.length > 0) {
      traces.push({
        x: east,
        y: north,
        z: up,
        type: "scatter3d",
        mode: "lines",
        line: { color: PALETTE.accent, width: 4 },
        customdata: timeS,
        meta: { cursorDataset: "current" },
        hovertemplate:
          "E %{x:.1f} km · N %{y:.1f} km · Up %{z:.1f} km<extra></extra>",
        name: t("gncLiveLab.legendCurrent"),
      } as unknown as PlotlyTypes.Data);
      // Launch marker (large green dot at origin / first sample) so the
      // operator instantly orients the 3D scene (Rule #88 disclosure
      // proximity — the marker IS the disclosure of "this is launch").
      const e0 = east[0];
      const n0 = north[0];
      const u0 = up[0];
      if (
        typeof e0 === "number" &&
        typeof n0 === "number" &&
        typeof u0 === "number"
      ) {
        traces.push({
          x: [e0],
          y: [n0],
          z: [u0],
          type: "scatter3d",
          mode: "markers",
          marker: { size: 5, color: "#22c55e", symbol: "circle" },
          hovertemplate: t("gncLiveLab.markerLaunch") + "<extra></extra>",
          name: t("gncLiveLab.markerLaunch"),
        } as unknown as PlotlyTypes.Data);
      }
      // Apogee marker (peak altitude) — same pattern, gold dot.
      let apoIdx = 0;
      let apoUp = -Infinity;
      for (let i = 0; i < up.length; i++) {
        const v = up[i] as number;
        if (v > apoUp) {
          apoUp = v;
          apoIdx = i;
        }
      }
      const ae = east[apoIdx];
      const an = north[apoIdx];
      const au = up[apoIdx];
      if (
        typeof ae === "number" &&
        typeof an === "number" &&
        typeof au === "number" &&
        Number.isFinite(au) &&
        au > 0
      ) {
        traces.push({
          x: [ae],
          y: [an],
          z: [au],
          type: "scatter3d",
          mode: "markers",
          marker: { size: 5, color: "#d8a83a", symbol: "diamond" },
          hovertemplate: t("gncLiveLab.markerApogee") + "<extra></extra>",
          name: t("gncLiveLab.markerApogee"),
        } as unknown as PlotlyTypes.Data);
      }
      const targetNed = lab.currentTrajectory.meta.targetPoseNed;
      if (targetNed && targetNed.every(Number.isFinite)) {
        traces.push({
          x: [targetNed[1] / 1000],
          y: [targetNed[0] / 1000],
          z: [-targetNed[2] / 1000],
          type: "scatter3d",
          mode: "markers",
          marker: { size: 7, color: "#ef4444", symbol: "x" },
          hovertemplate: t("gncLiveLab.markerTarget") + "<extra></extra>",
          name: t("gncLiveLab.markerTarget"),
        } as unknown as PlotlyTypes.Data);
      }
      const targetReachTimeS = lab.currentTrajectory.meta.timeOfTargetReachS;
      const cpaTimeS = lab.currentTrajectory.meta.timeOfCpaS;
      const eventTimeS =
        typeof targetReachTimeS === "number" &&
        Number.isFinite(targetReachTimeS)
          ? targetReachTimeS
          : cpaTimeS;
      const eventLabel =
        eventTimeS === targetReachTimeS
          ? t("gncLiveLab.markerTargetReach")
          : t("gncLiveLab.markerCpa");
      if (typeof eventTimeS === "number" && Number.isFinite(eventTimeS)) {
        let cpaIdx = 0;
        let cpaDt = Number.POSITIVE_INFINITY;
        for (let i = 0; i < timeS.length; i++) {
          const dt = Math.abs(timeS[i]! - eventTimeS);
          if (dt < cpaDt) {
            cpaDt = dt;
            cpaIdx = i;
          }
        }
        if (
          Number.isFinite(east[cpaIdx]) &&
          Number.isFinite(north[cpaIdx]) &&
          Number.isFinite(up[cpaIdx])
        ) {
          traces.push({
            x: [east[cpaIdx]],
            y: [north[cpaIdx]],
            z: [up[cpaIdx]],
            type: "scatter3d",
            mode: "markers",
            marker: { size: 6, color: "#f97316", symbol: "diamond" },
            hovertemplate:
              `${eventLabel} · t=${eventTimeS.toFixed(3)} s` +
              "<extra></extra>",
            name: eventLabel,
          } as unknown as PlotlyTypes.Data);
        }
      }
    }
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      trajEl3d.value,
      t("gncLiveLab.axis3dUp"),
      hostPlotHeight(trajEl3d.value, 420, 168),
    );
    return;
  }
  const layout3d = {
    ...plotSurfaceLayout(),
    margin: { t: 0, r: 0, b: 0, l: 0 },
    showlegend: false,
    scene: {
      bgcolor: activePlotSurfaceColor(),
      camera: {
        // 30° elevation, 35° azimuth — a stable opening view that
        // works for both ballistic arcs and cruise paths. Operator
        // can orbit; Plotly persists the camera across `react()` calls
        // when the layout id matches (no janky reset on data refresh).
        eye: { x: 1.7, y: 1.7, z: 0.95 },
      },
      xaxis: {
        title: { text: t("gncLiveLab.axis3dEast"), font: baseAxis.titlefont },
        backgroundcolor: activePlotSurfaceColor(),
        gridcolor: PALETTE.line,
        zerolinecolor: PALETTE.line,
        showspikes: false,
        color: PALETTE.text,
      },
      yaxis: {
        title: { text: t("gncLiveLab.axis3dNorth"), font: baseAxis.titlefont },
        backgroundcolor: activePlotSurfaceColor(),
        gridcolor: PALETTE.line,
        zerolinecolor: PALETTE.line,
        showspikes: false,
        color: PALETTE.text,
      },
      zaxis: {
        title: { text: t("gncLiveLab.axis3dUp"), font: baseAxis.titlefont },
        backgroundcolor: activePlotSurfaceColor(),
        gridcolor: PALETTE.line,
        zerolinecolor: PALETTE.line,
        showspikes: false,
        color: PALETTE.text,
      },
      aspectmode: "data",
    },
    height: hostPlotHeight(trajEl3d.value, 420, 168),
  } as unknown as Partial<PlotlyTypes.Layout>;
  await P.react(trajEl3d.value, traces, layout3d, {
    responsive: true,
    displayModeBar: false,
  });
}

async function drawAccel(): Promise<void> {
  if (!chartPageVisible("overview")) return;
  if (!accelEl.value) return;
  const P = await ensurePlotly();
  // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — purge only when both are gone.
  if (bothEmpty.value) {
    purgePlotHost(accelEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = pairedTraces(
    accelSeries,
    t("gncLiveLab.legendRef"),
    t("gncLiveLab.legendCurrent"),
    "#d8a83a",
  );
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      accelEl.value,
      "g (—)",
      hostPlotHeight(accelEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    accelEl.value,
    traces,
    miniLayout("g (—)", hostPlotHeight(accelEl.value, 160, 72)),
    {
      responsive: true,
      displayModeBar: false,
    },
  );
}

// Per-axis colours for the attitude chart (pitch is the operator-watched
// axis for tail-controlled missiles; roll/yaw stay muted to avoid
// over-loading the 6-trace overlay).
const ATT_COLORS: Record<"pitch" | "roll" | "yaw", string> = {
  pitch: PALETTE.accent,
  roll: "#aaa48a",
  yaw: "#c4a3a3",
} as const;

async function drawAttitude(): Promise<void> {
  if (!chartPageVisible("overview")) return;
  if (!attEl.value) return;
  const P = await ensurePlotly();
  // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — purge only when both are gone.
  if (bothEmpty.value && lab.missionReference === null) {
    purgePlotHost(attEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  if (lab.missionReference) {
    const missionAttitude = plotMissionAttitude(lab.missionReference.attitude);
    traces.push(
      {
        x: missionAttitude.map((sample) => sample.timeS),
        y: missionAttitude.map((sample) => sample.pitchDeg),
        type: "scatter",
        mode: "lines",
        line: missionReferenceLine(2),
        name: t("gncLiveLab.missionReference.pitch"),
        hovertemplate: `%{x:.2f}s · %{y:.3f}°<extra>${lab.missionReference.label} · pitch command</extra>`,
      } as unknown as PlotlyTypes.Data,
      {
        x: missionAttitude.map((sample) => sample.timeS),
        y: missionAttitude.map((sample) => sample.bearingDeg),
        type: "scatter",
        mode: "lines",
        line: missionReferenceLine(1.5, REFERENCE_DOT_DASH),
        name: t("gncLiveLab.missionReference.bearing"),
        hovertemplate: `%{x:.2f}s · %{y:.3f}°<extra>${lab.missionReference.label} · bearing command</extra>`,
      } as unknown as PlotlyTypes.Data,
    );
  }
  const axes: Array<"pitch" | "roll" | "yaw"> = ["pitch", "roll", "yaw"];
  for (const ax of axes) {
    traces.push(
      ...pairedTraces(
        (d) => attSeries(d, ax),
        `ref ${ax}`,
        `cur ${ax}`,
        ATT_COLORS[ax],
      ),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      attEl.value,
      "θ (°)",
      hostPlotHeight(attEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    attEl.value,
    traces,
    miniLayout("θ (°)", hostPlotHeight(attEl.value, 160, 72)),
    {
      responsive: true,
      displayModeBar: false,
    },
  );
}

async function drawEnv(): Promise<void> {
  if (!chartPagesVisible("overview", "aero")) return;
  if (!envEl.value) return;
  const P = await ensurePlotly();
  // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — purge only when both are gone.
  if (bothEmpty.value) {
    purgePlotHost(envEl.value);
    return;
  }
  // Mach (left axis) + Q in kPa (right axis). One chart, two scales —
  // operator sees the flight envelope without leaving the Lab.
  const traces: PlotlyTypes.Data[] = [];
  const machRef = lab.referenceTrajectory
    ? envSeries(lab.referenceTrajectory)
    : null;
  const machCur = lab.currentTrajectory
    ? envSeries(lab.currentTrajectory)
    : null;
  if (machRef) {
    traces.push({
      x: machRef.t,
      y: machRef.mach,
      type: "scatter",
      mode: "lines",
      line: referenceLine(1.5),
      hovertemplate: "%{x:.1f}s · M %{y:.2f}<extra>ref Mach</extra>",
      yaxis: "y",
    } as unknown as PlotlyTypes.Data);
    traces.push({
      x: machRef.t,
      y: machRef.qKpa,
      type: "scatter",
      mode: "lines",
      line: referenceLine(1.5, REFERENCE_DOT_DASH),
      hovertemplate: "%{x:.1f}s · Q %{y:.1f} kPa<extra>ref Q</extra>",
      yaxis: "y2",
    } as unknown as PlotlyTypes.Data);
  }
  if (machCur) {
    traces.push({
      x: machCur.t,
      y: machCur.mach,
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.accent, width: 2 },
      hovertemplate: "%{x:.1f}s · M %{y:.2f}<extra>cur Mach</extra>",
      yaxis: "y",
    } as unknown as PlotlyTypes.Data);
    traces.push({
      x: machCur.t,
      y: machCur.qKpa,
      type: "scatter",
      mode: "lines",
      line: { color: "#d8a83a", width: 2 }, // gold for Q (distinct from Mach accent)
      hovertemplate: "%{x:.1f}s · Q %{y:.1f} kPa<extra>cur Q</extra>",
      yaxis: "y2",
    } as unknown as PlotlyTypes.Data);
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      envEl.value,
      "Mach",
      hostPlotHeight(envEl.value, 180, 72),
    );
    return;
  }
  const layout = miniLayout("Mach", hostPlotHeight(envEl.value, 180, 72));
  layout.yaxis = {
    ...layout.yaxis,
    title: { text: "Mach (—)", font: baseAxis.titlefont },
  };
  layout.yaxis2 = {
    ...baseAxis,
    title: { text: "Q (kPa)", font: baseAxis.titlefont },
    overlaying: "y",
    side: "right",
    showgrid: false,
  } as unknown as Partial<PlotlyTypes.LayoutAxis>;
  await P.react(envEl.value, traces, layout, {
    responsive: true,
    displayModeBar: false,
  });
}

// ── J-MARGINS-MIGRATE (B.1b) — GM/PM stability-margins band ────────
// Reads the SHARED sweep result (module-singleton composable — the
// Stage 3 margins card drives the POST; this band only interpolates
// GM/PM onto the flight's Mach(t) axis). Provenance is honest
// (Rule #34): a fixed-altitude sweep is labelled "fixed-altitude
// estimate"; after a run the trajectory-derived re-sweep upgrades the
// tag to "trajectory-derived".
const marginsSweep = useStabilityMarginsSweep();
const saturationAuthority = useSaturationAuthority();

/** trajectory-derived ⇔ the sweep points carry varying altitudes. */
const marginsProvenanceKey = computed<string>(() => {
  const pts = marginsSweep.points.value;
  if (pts.length < 2) return "gncLiveLab.marginsFixedAlt";
  const alts = new Set(pts.map((p) => Math.round(p.altitude_m)));
  return alts.size > 1
    ? "gncLiveLab.marginsTrajectoryDerived"
    : "gncLiveLab.marginsFixedAlt";
});

const marginsAvailable = computed<boolean>(
  () =>
    marginsSweep.points.value.length >= 2 &&
    (lab.currentTrajectory !== null || lab.referenceTrajectory !== null),
);

/** Interpolate the sweep's GM/PM onto the flight's Mach(t). Samples
 * whose Mach falls outside the sweep range yield null (Plotly gap) —
 * no extrapolated margins (Rule #36). */
function marginSeriesOverTime(dataset: TelemetryDataset): {
  t: number[];
  gm: Array<number | null>;
  pm: Array<number | null>;
} {
  const pts = marginsSweep.points.value;
  const gmPts = pts.filter((p) => p.gm_found).sort((a, b) => a.mach - b.mach);
  const pmPts = pts.filter((p) => p.pm_found).sort((a, b) => a.mach - b.mach);
  const interp = (
    grid: Array<{ mach: number }>,
    values: number[],
    mach: number,
  ): number | null => {
    if (grid.length < 2) return null;
    if (mach < grid[0]!.mach || mach > grid[grid.length - 1]!.mach) return null;
    for (let i = 1; i < grid.length; i++) {
      if (mach <= grid[i]!.mach) {
        const m0 = grid[i - 1]!.mach;
        const m1 = grid[i]!.mach;
        const f = m1 > m0 ? (mach - m0) / (m1 - m0) : 0;
        return values[i - 1]! + f * (values[i]! - values[i - 1]!);
      }
    }
    return null;
  };
  const gmVals = gmPts.map((p) => p.gm_db);
  const pmVals = pmPts.map((p) => p.pm_deg);
  const t: number[] = [];
  const gm: Array<number | null> = [];
  const pm: Array<number | null> = [];
  for (const s of plotTelemetrySamples(dataset)) {
    if (typeof s.mach !== "number" || !Number.isFinite(s.mach)) continue;
    t.push(s.t);
    gm.push(interp(gmPts, gmVals, s.mach));
    pm.push(interp(pmPts, pmVals, s.mach));
  }
  return { t, gm, pm };
}

async function drawMargins(): Promise<void> {
  if (!chartPageVisible("diag")) return;
  if (!marginsEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value || !marginsAvailable.value) {
    purgePlotHost(marginsEl.value);
    return;
  }
  const dataset = lab.currentTrajectory ?? lab.referenceTrajectory;
  if (!dataset) return;
  const { t: ts, gm, pm } = marginSeriesOverTime(dataset);
  if (ts.length === 0) {
    await drawNoSeries(
      P,
      marginsEl.value,
      "GM (dB)",
      hostPlotHeight(marginsEl.value, 180, 72),
    );
    return;
  }
  const reqGm = marginsSweep.result.value?.required_gm_db ?? 6;
  const reqPm = marginsSweep.result.value?.required_pm_deg ?? 30;
  const tMin = ts[0]!;
  const tMax = ts[ts.length - 1]!;
  const traces: PlotlyTypes.Data[] = [
    {
      x: ts,
      y: gm,
      type: "scatter",
      mode: "lines",
      connectgaps: false,
      line: { color: PALETTE.accent, width: 2 },
      hovertemplate: "%{x:.1f}s · GM %{y:.1f} dB<extra></extra>",
      yaxis: "y",
    } as unknown as PlotlyTypes.Data,
    {
      x: ts,
      y: pm,
      type: "scatter",
      mode: "lines",
      connectgaps: false,
      line: { color: "#d8a83a", width: 2 },
      hovertemplate: "%{x:.1f}s · PM %{y:.1f}°<extra></extra>",
      yaxis: "y2",
    } as unknown as PlotlyTypes.Data,
    {
      x: [tMin, tMax],
      y: [reqGm, reqGm],
      type: "scatter",
      mode: "lines",
      line: { color: "#dc2626", width: 1, dash: "dot" },
      hovertemplate: `Jackson GM floor ${reqGm} dB<extra></extra>`,
      yaxis: "y",
    } as unknown as PlotlyTypes.Data,
    {
      x: [tMin, tMax],
      y: [reqPm, reqPm],
      type: "scatter",
      mode: "lines",
      line: { color: "#f87171", width: 1, dash: "dot" },
      hovertemplate: `Jackson PM floor ${reqPm}°<extra></extra>`,
      yaxis: "y2",
    } as unknown as PlotlyTypes.Data,
  ];
  const layout = miniLayout(
    "GM (dB)",
    hostPlotHeight(marginsEl.value, 180, 72),
  );
  layout.yaxis2 = {
    ...baseAxis,
    title: { text: "PM (°)", font: baseAxis.titlefont },
    overlaying: "y",
    side: "right",
    showgrid: false,
  } as unknown as Partial<PlotlyTypes.LayoutAxis>;
  layout.annotations = [
    {
      x: 0.99,
      y: 1.08,
      xref: "paper",
      yref: "paper",
      xanchor: "right",
      text: t(marginsProvenanceKey.value),
      showarrow: false,
      font: {
        family: "JetBrains Mono, ui-monospace",
        size: 9,
        color: PALETTE.text,
      },
    } as Partial<PlotlyTypes.Annotations>,
  ];
  await P.react(marginsEl.value, traces, layout, {
    responsive: true,
    displayModeBar: false,
  });
}

async function drawGuidance(): Promise<void> {
  if (!chartPageVisible("gnc")) return;
  if (!guidanceEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(guidanceEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const domain = selectedGuidanceCommandDomain.value;
  let yTitle = "command";

  if (domain === "acceleration_ned") {
    yTitle = "a_cmd (m/s²)";
    const axes = ["N", "E", "D"] as const;
    for (let axis = 0; axis < 3; axis++) {
      traces.push(
        ...pairedTraces(
          (d) =>
            traceVecSeries(
              d,
              (s) =>
                s.guidance.has_accel_cmd ? s.guidance.accel_cmd_ned : null,
              axis as 0 | 1 | 2,
            ),
          `ref a_cmd ${axes[axis]}`,
          `cur a_cmd ${axes[axis]}`,
          TRACE_AXIS_COLORS[axis],
        ),
      );
    }
  } else if (domain === "attitude_quaternion") {
    yTitle = "attitude cmd (°)";
    const axes = ["roll", "pitch", "yaw"] as const;
    for (const axis of axes) {
      traces.push(
        ...pairedTraces(
          (d) =>
            traceScalarSeries(d, (sample) =>
              sample.guidance.has_quat_cmd
                ? quaternionToEulerDeg(sample.guidance.quat_cmd)[axis]
                : null,
            ),
          `ref ${axis} cmd`,
          `cur ${axis} cmd`,
          ATT_COLORS[axis],
        ),
      );
    }
  } else if (domain === "body_rate") {
    yTitle = "ω_cmd (°/s)";
    const axes = ["p", "q", "r"] as const;
    for (let axis = 0; axis < 3; axis++) {
      traces.push(
        ...pairedTraces(
          (d) =>
            traceVecSeries(
              d,
              (s) => (s.guidance.has_omega_cmd ? s.guidance.omega_cmd : null),
              axis as 0 | 1 | 2,
              180 / Math.PI,
            ),
          `ref ω_cmd ${axes[axis]}`,
          `cur ω_cmd ${axes[axis]}`,
          TRACE_AXIS_COLORS[axis],
        ),
      );
    }
  } else if (domain === "angular_acceleration_body") {
    yTitle = "α_cmd (°/s²)";
    const axes = ["p", "q", "r"] as const;
    for (let axis = 0; axis < 3; axis++) {
      traces.push(
        ...pairedTraces(
          (d) =>
            traceVecSeries(
              d,
              (s) =>
                s.guidance.has_angular_accel_cmd
                  ? s.guidance.angular_accel_cmd_body
                  : null,
              axis as 0 | 1 | 2,
              180 / Math.PI,
            ),
          `ref α_cmd ${axes[axis]}`,
          `cur α_cmd ${axes[axis]}`,
          TRACE_AXIS_COLORS[axis],
        ),
      );
    }
  } else if (domain === "altitude_setpoint") {
    yTitle = "h_setpoint (m)";
    traces.push(
      ...pairedTraces(
        (d) =>
          traceScalarSeries(d, (sample) =>
            sample.guidance.has_alt_setpoint === true
              ? (sample.guidance.alt_setpoint_m ?? null)
              : null,
          ),
        "ref h_setpoint",
        "cur h_setpoint",
        PALETTE.accent,
      ),
    );
  } else if (domain === "thrust") {
    yTitle = "T_cmd (N)";
    traces.push(
      ...pairedTraces(
        (d) =>
          traceScalarSeries(d, (sample) =>
            sample.guidance.has_thrust_cmd ? sample.guidance.thrust_cmd : null,
          ),
        "ref T_cmd",
        "cur T_cmd",
        PALETTE.accent,
      ),
    );
  } else if (domain === "direct_fin") {
    yTitle = "δ_direct (°)";
    for (let axis = 0; axis < 4; axis++) {
      traces.push(
        ...pairedTraces(
          (d) =>
            traceArraySeries(
              d,
              (sample) =>
                sample.guidance.has_fin_cmd_direct === true
                  ? (sample.guidance.fin_cmd_direct ?? null)
                  : null,
              axis,
              180 / Math.PI,
            ),
          `ref δ${axis + 1}`,
          `cur δ${axis + 1}`,
          TRACE_AXIS_COLORS[axis % 3]!,
        ),
      );
    }
  }
  // J-MARGINS-MIGRATE §F.canvas (plan §10.7) — |a_cmd|(t) vs the vehicle's
  // AVAILABLE fin authority (n_available_g × g₀ from the Accel Saturation
  // card's aero-derived analysis — Rule #37, never hand-typed). The region
  // ABOVE the authority line is shaded red: time spans where guidance asked
  // for more lateral acceleration than the airframe can generate
  // (actual saturation, not the pre-run covariance prediction).
  const G0_MPS2 = 9.80665;
  const nAvailG = saturationAuthority.nAvailableG.value;
  if (
    domain === "acceleration_ned" &&
    nAvailG != null &&
    lab.currentTrajectory
  ) {
    const mag = ((): { t: number[]; v: number[] } => {
      const tArr: number[] = [];
      const vArr: number[] = [];
      for (const sample of traceSamples(lab.currentTrajectory)) {
        if (!sample.guidance.has_accel_cmd) continue;
        const vec = sample.guidance.accel_cmd_ned;
        const m = Math.hypot(vec[0], vec[1], vec[2]);
        if (!Number.isFinite(m)) continue;
        tArr.push(sample.t);
        vArr.push(m);
      }
      return { t: tArr, v: vArr };
    })();
    if (mag.t.length > 1) {
      const aAvail = nAvailG * G0_MPS2;
      const dataMax = Math.max(...mag.v, aAvail);
      const bandTop = dataMax * 1.08;
      const t0 = mag.t[0]!;
      const t1 = mag.t[mag.t.length - 1]!;
      // authority line (dashed red)
      traces.push({
        x: [t0, t1],
        y: [aAvail, aAvail],
        type: "scatter",
        mode: "lines",
        line: { color: "#dc2626", width: 1.5, dash: "dash" },
        hovertemplate: `n_avail · %{y:.1f} m/s² (${nAvailG.toFixed(1)} g)<extra>authority</extra>`,
        name: "n_avail",
      } as unknown as PlotlyTypes.Data);
      // saturation zone shading (fill between authority line and band top)
      traces.push({
        x: [t0, t1],
        y: [bandTop, bandTop],
        type: "scatter",
        mode: "lines",
        line: { width: 0 },
        fill: "tonexty",
        fillcolor: "rgba(220, 38, 38, 0.08)",
        hoverinfo: "skip",
        showlegend: false,
        name: "saturation zone",
      } as unknown as PlotlyTypes.Data);
      // |a_cmd| magnitude (the curve judged against the authority)
      traces.push({
        x: mag.t,
        y: mag.v,
        type: "scatter",
        mode: "lines",
        line: { color: "#f59e0b", width: 2 },
        hovertemplate: "%{x:.1f}s · |a_cmd| %{y:.1f} m/s²<extra></extra>",
        name: "|a_cmd|",
      } as unknown as PlotlyTypes.Data);
    }
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      guidanceEl.value,
      yTitle,
      hostPlotHeight(guidanceEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    guidanceEl.value,
    traces,
    miniLayout(yTitle, hostPlotHeight(guidanceEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

async function drawControl(): Promise<void> {
  if (!chartPageVisible("gnc")) return;
  if (!controlEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(controlEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const axes = ["Mx", "My", "Mz"] as const;
  for (let axis = 0; axis < 3; axis++) {
    traces.push(
      ...pairedTraces(
        (d) =>
          traceVecSeries(
            d,
            (s) => (s.control_fired ? s.control.moment_body : null),
            axis as 0 | 1 | 2,
          ),
        `ref ${axes[axis]}`,
        `cur ${axes[axis]}`,
        TRACE_AXIS_COLORS[axis],
      ),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      controlEl.value,
      "M body (N·m)",
      hostPlotHeight(controlEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    controlEl.value,
    traces,
    miniLayout("M body (N·m)", hostPlotHeight(controlEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

async function drawActuatorTrace(): Promise<void> {
  if (!chartPageVisible("gnc")) return;
  if (!actuatorTraceEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(actuatorTraceEl.value);
    return;
  }
  const dataset = firstTraceDataset();
  const n = traceFinCount.value;
  if (!dataset || n === 0) {
    await drawNoSeries(
      P,
      actuatorTraceEl.value,
      "δ cmd / actual (°)",
      hostPlotHeight(actuatorTraceEl.value, 160, 72),
    );
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const RAD_TO_DEG = 180 / Math.PI;
  const colors = [PALETTE.accent, "#d8a83a", "#aaa48a", "#c4a3a3"] as const;
  for (let i = 0; i < Math.min(n, 4); i++) {
    const cmd = traceArraySeries(
      dataset,
      (s) => s.actuator.fin_cmd,
      i,
      RAD_TO_DEG,
    );
    const actual = traceArraySeries(
      dataset,
      (s) => s.actual.fin_deflections,
      i,
      RAD_TO_DEG,
    );
    const color = colors[i] ?? PALETTE.accent;
    if (cmd.t.length > 0) {
      traces.push({
        x: cmd.t,
        y: cmd.v,
        type: "scatter",
        mode: "lines",
        line: { color, width: 2 },
        hovertemplate: `%{x:.1f}s · %{y:.2f}°<extra>cmd δ${i + 1}</extra>`,
        name: `cmd δ${i + 1}`,
      } as unknown as PlotlyTypes.Data);
    }
    if (actual.t.length > 0) {
      traces.push({
        x: actual.t,
        y: actual.v,
        type: "scatter",
        mode: "lines",
        line: { color, width: 1.5, dash: "dash" },
        hovertemplate: `%{x:.1f}s · %{y:.2f}°<extra>actual δ${i + 1}</extra>`,
        name: `actual δ${i + 1}`,
      } as unknown as PlotlyTypes.Data);
    }
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      actuatorTraceEl.value,
      "δ cmd / actual (°)",
      hostPlotHeight(actuatorTraceEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    actuatorTraceEl.value,
    traces,
    miniLayout(
      "δ cmd / actual (°)",
      hostPlotHeight(actuatorTraceEl.value, 160, 72),
    ),
    { responsive: true, displayModeBar: false },
  );
}

/**
 * J-GNC-NAVHEALTH-AXES — stacked, independently-scaled rows sharing one x-axis.
 *
 * `miniLayout` puts every series on ONE linear y-axis. That is correct while
 * the series share a unit, and wrong the moment they do not: the navigation
 * health chart plots a covariance trace (which spikes several orders of
 * magnitude at filter initialisation), an innovation norm, a dimensionless χ²
 * statistic and a monotonic rejection COUNTER together. The chart's own
 * contract already concedes the problem — its declared unit is literally
 * `"mixed; trace labels authoritative"` — so a shared linear axis lets the
 * largest transient own the full range and crushes every other trace onto the
 * zero line. Roughly the entire plot area renders empty.
 *
 * The two obvious shortcuts are both wrong here:
 *
 *   * a log axis silently DROPS non-positive samples, and the rejection
 *     counter legitimately sits at 0 for most of a healthy flight — that is
 *     evidence disappearing without disclosure (Rule #13);
 *   * normalising to a common scale is prohibited by the chart contract
 *     (`normalization: unavailable` — no authoritative like-for-like
 *     denominator is published), and would invent a comparison (Rule #34).
 *
 * One row per quantity keeps every sample, keeps every unit honest, and lets
 * each row autoscale to its own data. Each row is labelled with its series
 * name, which also restores series identification: `miniLayout` disables the
 * legend, so before this the ONLY place the series were named was the card
 * title — and that title is exactly what gets truncated at cockpit width.
 */
function stackedRowLayout(
  rowLabels: readonly string[],
  height: number,
): Partial<PlotlyTypes.Layout> {
  const base = miniLayout(rowLabels[0] ?? "", height);
  const rows = Math.max(1, rowLabels.length);
  // Reserve a gap so adjacent rows never share tick labels.
  const gap = rows > 1 ? 0.06 : 0;
  const rowSpan = (1 - gap * (rows - 1)) / rows;
  const layout: Record<string, unknown> = { ...base };
  rowLabels.forEach((label, index) => {
    // Row 0 is the TOP row, so domains are laid out downward from 1.
    const top = 1 - index * (rowSpan + gap);
    layout[index === 0 ? "yaxis" : `yaxis${index + 1}`] = {
      ...baseAxis,
      domain: [Math.max(0, top - rowSpan), top],
      title: { text: label, font: baseAxis.titlefont },
    };
  });
  return layout as Partial<PlotlyTypes.Layout>;
}

async function drawNavHealth(): Promise<void> {
  if (!chartPageVisible("diag")) return;
  if (!navHealthEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(navHealthEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const rowLabels: string[] = [];
  // Each row carries its OWN unit in its axis title. The four quantities are
  // dimensionally unrelated — a covariance trace is m², an innovation norm is
  // m, χ² is dimensionless and rejections are a count — so a row labelled only
  // "P trace" left the operator to guess the dimension of the number being
  // read. The chart's declared unit is literally "mixed", which is exactly why
  // the per-row unit has to be stated (Rule #119 dimensional safety, Rule #88).
  const specs = [
    [
      "P trace (m²)",
      (s: GncTraceSample) =>
        s.nav.has_covariance ? s.nav.covariance_trace : null,
      PALETTE.accent,
    ],
    [
      "|innovation| (m)",
      (s: GncTraceSample) =>
        s.nav.has_filter_diagnostics ? s.nav.innovation_norm : null,
      "#d8a83a",
    ],
    [
      "χ² (—)",
      (s: GncTraceSample) =>
        s.nav.has_filter_diagnostics ? s.nav.innovation_chi2 : null,
      "#c4a3a3",
    ],
    [
      "rejects (count)",
      (s: GncTraceSample) =>
        s.nav.has_filter_diagnostics ? s.nav.rejections_total : null,
      "#aaa48a",
    ],
  ] as const;
  for (const [label, pick, color] of specs) {
    const rowTraces = pairedTraces(
      (d) => traceScalarSeries(d, pick),
      `ref ${label}`,
      `cur ${label}`,
      color,
    );
    // A quantity the run never published gets no row at all, rather than an
    // empty band claiming a measurement exists (Rule #36).
    if (rowTraces.length === 0) continue;
    const axisSuffix = rowLabels.length === 0 ? "" : `${rowLabels.length + 1}`;
    for (const trace of rowTraces) {
      (trace as { yaxis?: string }).yaxis = `y${axisSuffix}`;
    }
    rowLabels.push(label);
    traces.push(...rowTraces);
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      navHealthEl.value,
      "filter health",
      hostPlotHeight(navHealthEl.value, 180, 72),
    );
    return;
  }
  await P.react(
    navHealthEl.value,
    traces,
    stackedRowLayout(
      rowLabels,
      // Each row needs its own vertical budget; one shared 180 px band across
      // four quantities is what made the crushed traces unreadable.
      hostPlotHeight(
        navHealthEl.value,
        Math.max(180, rowLabels.length * 64),
        72,
      ),
    ),
    { responsive: true, displayModeBar: false },
  );
}

async function drawControllerDiagnostics(): Promise<void> {
  if (!chartPageVisible("diag")) return;
  if (!controllerDiagEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(controllerDiagEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const specs = [
    [
      "|ω int|",
      (d: TelemetryDataset) =>
        traceVecNormSeries(d, (s) =>
          s.control.has_pid_integrators ? s.control.omega_integrator : null,
        ),
      PALETTE.accent,
    ],
    [
      "|θ int|",
      (d: TelemetryDataset) =>
        traceVecNormSeries(d, (s) =>
          s.control.has_pid_integrators ? s.control.attitude_integrator : null,
        ),
      "#d8a83a",
    ],
    [
      "|surface|",
      (d: TelemetryDataset) =>
        traceVecNormSeries(d, (s) =>
          s.control.has_sliding_diagnostics ? s.control.sliding_surface : null,
        ),
      "#c4a3a3",
    ],
    [
      "|M unsat|",
      (d: TelemetryDataset) =>
        traceVecNormSeries(d, (s) =>
          s.control.has_sliding_diagnostics || s.control.has_hinf_diagnostics
            ? s.control.unsat_moment_body
            : null,
        ),
      "#aaa48a",
    ],
    [
      "MPC rp",
      (d: TelemetryDataset) =>
        traceScalarSeries(d, (s) =>
          s.control.has_mpc_diagnostics ? s.control.mpc_primal_residual : null,
        ),
      "#7dd3fc",
    ],
    [
      "MPC rd",
      (d: TelemetryDataset) =>
        traceScalarSeries(d, (s) =>
          s.control.has_mpc_diagnostics ? s.control.mpc_dual_residual : null,
        ),
      "#f0abfc",
    ],
    [
      "H∞ |x|",
      (d: TelemetryDataset) =>
        traceScalarSeries(d, (s) =>
          s.control.has_hinf_diagnostics ? s.control.hinf_state_l1 : null,
        ),
      "#86efac",
    ],
    [
      "LQR ‖K‖",
      (d: TelemetryDataset) =>
        traceScalarSeries(d, (s) =>
          s.control.has_lqr_diagnostics ? s.control.lqr_gain_fro_norm : null,
        ),
      "#fda4af",
    ],
  ] as const;
  for (const [label, extract, color] of specs) {
    traces.push(
      ...pairedTraces(extract, `ref ${label}`, `cur ${label}`, color),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      controllerDiagEl.value,
      "controller diagnostics",
      hostPlotHeight(controllerDiagEl.value, 180, 72),
    );
    return;
  }
  await P.react(
    controllerDiagEl.value,
    traces,
    miniLayout(
      "controller diagnostics",
      hostPlotHeight(controllerDiagEl.value, 180, 72),
    ),
    { responsive: true, displayModeBar: false },
  );
}

async function drawAeroCoeffs(): Promise<void> {
  if (!chartPageVisible("aero")) return;
  if (!aeroCoeffEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(aeroCoeffEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const specs = [
    [
      "CA",
      (s: GncTraceSample) => s.actual.CA,
      (s: TelemetrySample) => s.CA,
      PALETTE.accent,
    ],
    [
      "CN",
      (s: GncTraceSample) => s.actual.CN,
      (s: TelemetrySample) => s.CN,
      "#d8a83a",
    ],
    [
      "CM",
      (s: GncTraceSample) => s.actual.CM,
      (s: TelemetrySample) => s.CM,
      "#c4a3a3",
    ],
    [
      "CM static",
      (s: GncTraceSample) => s.actual.CM_static ?? null,
      (s: TelemetrySample) => s.CM_static ?? null,
      "#8ecae6",
    ],
    [
      "CM damping",
      (s: GncTraceSample) => s.actual.CM_damping ?? null,
      (s: TelemetrySample) => s.CM_damping ?? null,
      "#90be6d",
    ],
    [
      "CM control",
      (s: GncTraceSample) => s.actual.CM_control ?? null,
      (s: TelemetrySample) => s.CM_control ?? null,
      "#f4a261",
    ],
    [
      "CM ref→CG",
      (s: GncTraceSample) => s.actual.CM_reference_transfer ?? null,
      (s: TelemetrySample) => s.CM_reference_transfer ?? null,
      "#e76f51",
    ],
  ] as const;
  for (const [label, tracePick, samplePick, color] of specs) {
    traces.push(
      ...pairedTraces(
        (d) => traceOrSampleScalarSeries(d, tracePick, samplePick),
        `ref ${label}`,
        `cur ${label}`,
        color,
      ),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      aeroCoeffEl.value,
      "C (—)",
      hostPlotHeight(aeroCoeffEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    aeroCoeffEl.value,
    traces,
    miniLayout("C (—)", hostPlotHeight(aeroCoeffEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

async function drawBodyLoads(): Promise<void> {
  if (!chartPagesVisible("overview", "aero")) return;
  if (!bodyLoadsEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(bodyLoadsEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const axes = ["Fx", "Fy", "Fz"] as const;
  for (let axis = 0; axis < 3; axis++) {
    traces.push(
      ...pairedTraces(
        (d) =>
          traceOrSampleVecSeries(
            d,
            (s) => s.actual.forces_body,
            (s) => s.forces_body,
            axis as 0 | 1 | 2,
            1 / 1000,
          ),
        `ref ${axes[axis]}`,
        `cur ${axes[axis]}`,
        TRACE_AXIS_COLORS[axis],
      ),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      bodyLoadsEl.value,
      "F body (kN)",
      hostPlotHeight(bodyLoadsEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    bodyLoadsEl.value,
    traces,
    miniLayout("F body (kN)", hostPlotHeight(bodyLoadsEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

// ── J-GNC-SURFACE Work A — terminal-guidance curves (page `terminal`) ─
// Every field below is ALREADY on the wire (GncGuidanceTraceOut) and was
// never drawn (the only guidance chart pre-surface was `accel_cmd_ned`).
// Each self-hides to a "No trace series" state when its `has_*` flag is
// absent (Rule #36) — the reference (passthrough × 3) legitimately has
// no OPN/LOS diagnostics, so those charts render truthfully empty for it.

const RAD_TO_DEG = 180 / Math.PI;

/** LOS rate (λ̇) per NED axis, rad/s → °/s. The core PN observable — it
 *  should fade toward zero on a clean intercept (Zarchan Ch.2). */
async function drawLosRate(): Promise<void> {
  if (!chartPageVisible("terminal")) return;
  if (!losRateEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(losRateEl.value);
    return;
  }
  const axes = ["N", "E", "D"] as const;
  const traces: PlotlyTypes.Data[] = [];
  for (let axis = 0; axis < 3; axis++) {
    traces.push(
      ...pairedTraces(
        (d) =>
          traceVecSeries(
            d,
            (s) =>
              s.guidance.has_los_los_rate ? s.guidance.los_los_rate : null,
            axis as 0 | 1 | 2,
            RAD_TO_DEG,
          ),
        `ref λ̇ ${axes[axis]}`,
        `cur λ̇ ${axes[axis]}`,
        TRACE_AXIS_COLORS[axis],
      ),
    );
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      losRateEl.value,
      "λ̇ (°/s)",
      hostPlotHeight(losRateEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    losRateEl.value,
    traces,
    miniLayout("λ̇ (°/s)", hostPlotHeight(losRateEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

/** Time-to-go estimate (s). The guidance law's own countdown; the
 *  terminal phase begins as it collapses toward zero. */
async function drawTimeToGo(): Promise<void> {
  if (!chartPageVisible("terminal")) return;
  if (!tgoEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(tgoEl.value);
    return;
  }
  const traces = pairedTraces(
    (d) =>
      traceScalarSeries(d, (s) =>
        s.guidance.has_time_to_go ? s.guidance.time_to_go : null,
      ),
    "ref t_go",
    "cur t_go",
  );
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      tgoEl.value,
      "t_go (s)",
      hostPlotHeight(tgoEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    tgoEl.value,
    traces,
    miniLayout("t_go (s)", hostPlotHeight(tgoEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

/** Zero-Effort-Miss ‖ZEM‖ (m) + current-run per-axis decomposition. The
 *  true intercept-quality predictor — it collapses toward the miss just
 *  before CPA (Zarchan Ch.3). Only OPN-diagnostic ticks contribute. */
async function drawZem(): Promise<void> {
  if (!chartPageVisible("terminal")) return;
  if (!zemEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(zemEl.value);
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  traces.push(
    ...pairedTraces(
      (d) => zemNormSeries(traceSamples(d)),
      "ref ‖ZEM‖",
      "cur ‖ZEM‖",
    ),
  );
  // Current-run per-axis (muted, thin) so the operator reads which
  // channel drives the miss without doubling the reference lines.
  const cur = lab.currentTrajectory;
  if (cur) {
    const axes = ["N", "E", "D"] as const;
    for (let axis = 0; axis < 3; axis++) {
      const { t, v } = traceVecSeries(
        cur,
        (s) => (s.guidance.has_opn_diagnostics ? s.guidance.opn_zem : null),
        axis as 0 | 1 | 2,
      );
      if (t.length === 0) continue;
      traces.push({
        x: t,
        y: v,
        type: "scatter",
        mode: "lines",
        line: { color: TRACE_AXIS_COLORS[axis], width: 1 },
        hovertemplate: `%{x:.1f}s · %{y:.1f} m<extra>ZEM ${axes[axis]}</extra>`,
        name: `ZEM ${axes[axis]}`,
      } as unknown as PlotlyTypes.Data);
    }
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      zemEl.value,
      "‖ZEM‖ (m)",
      hostPlotHeight(zemEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    zemEl.value,
    traces,
    miniLayout("‖ZEM‖ (m)", hostPlotHeight(zemEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

/** Closing velocity V_c (m/s). Distinguishes a head-on engagement from a
 *  tail-chase; feeds the PN t_go estimate. OPN-diagnostic ticks only. */
async function drawClosing(): Promise<void> {
  if (!chartPageVisible("terminal")) return;
  if (!closingEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(closingEl.value);
    return;
  }
  const traces = pairedTraces(
    (d) =>
      traceScalarSeries(d, (s) =>
        s.guidance.has_opn_diagnostics ? s.guidance.opn_closing_speed : null,
      ),
    "ref V_c",
    "cur V_c",
  );
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      closingEl.value,
      "V_c (m/s)",
      hostPlotHeight(closingEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    closingEl.value,
    traces,
    miniLayout("V_c (m/s)", hostPlotHeight(closingEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

/** Observed closest approach envelope R_min (m → km). The running
 *  minimum range; its final value is the miss (CPA). */
async function drawMinRange(): Promise<void> {
  if (!chartPageVisible("terminal")) return;
  if (!minRangeEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(minRangeEl.value);
    return;
  }
  const traces = pairedTraces(
    (d) =>
      traceScalarSeries(
        d,
        (s) => (s.guidance.has_min_range ? s.guidance.min_range_m : null),
        1 / 1000,
      ),
    "ref R_min",
    "cur R_min",
  );
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      minRangeEl.value,
      "R_min (km)",
      hostPlotHeight(minRangeEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    minRangeEl.value,
    traces,
    miniLayout("R_min (km)", hostPlotHeight(minRangeEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

/** LOS-filter rejections (cumulative count) — a step trace flagging
 *  seeker glitches gated by the fading-memory filter (Zarchan Ch.7). */
async function drawLosRejections(): Promise<void> {
  if (!chartPageVisible("terminal")) return;
  if (!losRejEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(losRejEl.value);
    return;
  }
  const dataset = firstTraceDataset();
  const series = dataset
    ? traceScalarSeries(dataset, (s) => s.guidance.los_filter_rejections)
    : { t: [], v: [] };
  if (series.t.length === 0) {
    await drawNoSeries(
      P,
      losRejEl.value,
      "rejections",
      hostPlotHeight(losRejEl.value, 160, 72),
    );
    return;
  }
  const trace = {
    x: series.t,
    y: series.v,
    type: "scatter",
    mode: "lines",
    line: { color: "#d8a83a", width: 2, shape: "hv" },
    hovertemplate: "%{x:.1f}s · %{y} rejections<extra></extra>",
    name: "LOS rejections",
  } as unknown as PlotlyTypes.Data;
  await P.react(
    losRejEl.value,
    [trace],
    miniLayout("rejections", hostPlotHeight(losRejEl.value, 160, 72)),
    { responsive: true, displayModeBar: false },
  );
}

/** Guidance-program Gantt — one horizontal bar per AUTHORED step over the
 *  activation window read back from the trace (Rule #38: distinct from
 *  the flight-phase panel above — this is the authored step timeline).
 *  Hidden for a single-law run (guidanceProgramTimeline returns []). */
async function drawProgramTimeline(): Promise<void> {
  if (!chartPageVisible("terminal")) return;
  if (!programTimelineEl.value) return;
  const P = await ensurePlotly();
  const cur = lab.currentTrajectory;
  const runEndS = cur?.meta?.durationSec ?? 0;
  const bars = guidanceProgramTimeline(
    cur?.meta?.guidanceProgramEffective ?? null,
    runEndS,
  ).filter(
    (b) => b.activated && Number.isFinite(b.startS) && Number.isFinite(b.endS),
  );
  if (bars.length === 0) {
    await drawNoSeries(
      P,
      programTimelineEl.value,
      "guidance step",
      hostPlotHeight(programTimelineEl.value, 160, 72),
    );
    return;
  }
  const y = bars.map((b) => `${b.index + 1}·${b.law_id}`);
  const base = bars.map((b) => b.startS);
  const width = bars.map((b) => Math.max(b.endS - b.startS, 1e-3));
  const colors = bars.map(
    (_b, i) => TRACE_AXIS_COLORS[i % TRACE_AXIS_COLORS.length]!,
  );
  const trace = {
    type: "bar",
    orientation: "h",
    y,
    x: width,
    base,
    marker: { color: colors, opacity: 0.85 },
    hovertemplate: "%{base:.1f}s → %{x:.1f}s wide<extra>%{y}</extra>",
    name: "program",
  } as unknown as PlotlyTypes.Data;
  const layout = miniLayout(
    "guidance step",
    hostPlotHeight(programTimelineEl.value, 160, 72),
  );
  layout.xaxis = {
    ...layout.xaxis,
    title: { text: "t (s)", font: baseAxis.titlefont },
  };
  layout.yaxis = {
    ...layout.yaxis,
    title: { text: "", font: baseAxis.titlefont },
    type: "category",
    automargin: true,
  };
  layout.barmode = "overlay";
  await P.react(programTimelineEl.value, [trace], layout, {
    responsive: true,
    displayModeBar: false,
  });
}

// ── J-GNC-SURFACE Work C — sensor measured-vs-truth (page `sensor`) ───
// The measured fields (nav.los_rate_meas_ned, nav.actuator_positions,
// nav.target_accel_est_ned, nav.seeker_gated) sit on the SAME gnc_trace
// tick as the geometric truth (guidance.los_los_rate) + the command
// (actuator.fin_cmd) — so the overlay aligns by construction, no cross-
// array time matching needed (Rule #20). All self-hide via `has_*`.

/** Seeker LOS rate: measured (accent) vs geometric truth (dashed). Shows
 *  the seeker noise floor the estimator must reject (Zarchan Ch.7). */
async function drawSeekerLos(): Promise<void> {
  if (!chartPageVisible("sensor")) return;
  if (!seekerLosEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(seekerLosEl.value);
    return;
  }
  const dataset = firstTraceDataset();
  const traces: PlotlyTypes.Data[] = [];
  if (dataset) {
    const truth = traceScalarSeries(
      dataset,
      (s) =>
        s.guidance.has_los_los_rate
          ? Math.hypot(...s.guidance.los_los_rate)
          : null,
      RAD_TO_DEG,
    );
    const meas = traceScalarSeries(
      dataset,
      (s) =>
        s.nav.has_los_rate_meas ? Math.hypot(...s.nav.los_rate_meas_ned) : null,
      RAD_TO_DEG,
    );
    if (truth.t.length > 0) {
      traces.push({
        x: truth.t,
        y: truth.v,
        type: "scatter",
        mode: "lines",
        line: referenceLine(1.5),
        hovertemplate: "%{x:.1f}s · %{y:.2f}°/s<extra>truth ‖λ̇‖</extra>",
        name: "truth ‖λ̇‖",
      } as unknown as PlotlyTypes.Data);
    }
    if (meas.t.length > 0) {
      traces.push({
        x: meas.t,
        y: meas.v,
        type: "scatter",
        mode: "lines",
        line: { color: PALETTE.accent, width: 2 },
        hovertemplate: "%{x:.1f}s · %{y:.2f}°/s<extra>measured ‖λ̇‖</extra>",
        name: "measured ‖λ̇‖",
      } as unknown as PlotlyTypes.Data);
    }
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      seekerLosEl.value,
      "λ̇ meas/truth (°/s)",
      hostPlotHeight(seekerLosEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    seekerLosEl.value,
    traces,
    miniLayout(
      "λ̇ meas/truth (°/s)",
      hostPlotHeight(seekerLosEl.value, 160, 72),
    ),
    { responsive: true, displayModeBar: false },
  );
}

/** Target-maneuver acceleration estimate ‖·‖ (m/s²) from the 3-state
 *  target model (Zarchan Ch.7 Listing 7.4). Estimate-only: the injected
 *  truth is a run-level constant, not carried per tick (Rule #36 — we
 *  label it an estimate, not a measured-vs-truth overlay). */
async function drawTargetAccelEst(): Promise<void> {
  if (!chartPageVisible("sensor")) return;
  if (!targetAccelEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(targetAccelEl.value);
    return;
  }
  const traces = pairedTraces(
    (d) =>
      traceScalarSeries(d, (s) =>
        s.nav.has_target_accel_est
          ? Math.hypot(...s.nav.target_accel_est_ned)
          : null,
      ),
    "ref est",
    "cur est",
  );
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      targetAccelEl.value,
      "‖a_tgt est‖ (m/s²)",
      hostPlotHeight(targetAccelEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    targetAccelEl.value,
    traces,
    miniLayout(
      "‖a_tgt est‖ (m/s²)",
      hostPlotHeight(targetAccelEl.value, 160, 72),
    ),
    { responsive: true, displayModeBar: false },
  );
}

/** Actuator command vs measured position (° per fin). Distinct from the
 *  GNC-page cmd-vs-actual trace: `nav.actuator_positions` is the SENSOR
 *  readback, so a gap here is a sensor lag / dropout, not a physical
 *  rate limit. */
async function drawSensorActuator(): Promise<void> {
  if (!chartPageVisible("sensor")) return;
  if (!sensorActuatorEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(sensorActuatorEl.value);
    return;
  }
  const dataset = firstTraceDataset();
  const finCountLocal = (() => {
    if (!dataset?.gncTrace) return 0;
    for (const s of dataset.gncTrace) {
      if (s.nav.has_actuator_positions && s.nav.actuator_positions.length > 0)
        return s.nav.actuator_positions.length;
      if (s.actuator.fin_cmd.length > 0) return s.actuator.fin_cmd.length;
    }
    return 0;
  })();
  if (!dataset || finCountLocal === 0) {
    await drawNoSeries(
      P,
      sensorActuatorEl.value,
      "δ cmd / measured (°)",
      hostPlotHeight(sensorActuatorEl.value, 160, 72),
    );
    return;
  }
  const traces: PlotlyTypes.Data[] = [];
  const colors = [PALETTE.accent, "#d8a83a", "#aaa48a", "#c4a3a3"] as const;
  for (let i = 0; i < Math.min(finCountLocal, 4); i++) {
    const cmd = traceArraySeries(
      dataset,
      (s) => s.actuator.fin_cmd,
      i,
      RAD_TO_DEG,
    );
    const meas = traceArraySeries(
      dataset,
      (s) => (s.nav.has_actuator_positions ? s.nav.actuator_positions : null),
      i,
      RAD_TO_DEG,
    );
    const color = colors[i] ?? PALETTE.accent;
    if (cmd.t.length > 0) {
      traces.push({
        x: cmd.t,
        y: cmd.v,
        type: "scatter",
        mode: "lines",
        line: { color, width: 2 },
        hovertemplate: `%{x:.1f}s · %{y:.2f}°<extra>cmd δ${i + 1}</extra>`,
        name: `cmd δ${i + 1}`,
      } as unknown as PlotlyTypes.Data);
    }
    if (meas.t.length > 0) {
      traces.push({
        x: meas.t,
        y: meas.v,
        type: "scatter",
        mode: "lines",
        line: { color, width: 1.25, dash: REFERENCE_LINE_DASH },
        hovertemplate: `%{x:.1f}s · %{y:.2f}°<extra>meas δ${i + 1}</extra>`,
        name: `meas δ${i + 1}`,
      } as unknown as PlotlyTypes.Data);
    }
  }
  if (traces.length === 0) {
    await drawNoSeries(
      P,
      sensorActuatorEl.value,
      "δ cmd / measured (°)",
      hostPlotHeight(sensorActuatorEl.value, 160, 72),
    );
    return;
  }
  await P.react(
    sensorActuatorEl.value,
    traces,
    miniLayout(
      "δ cmd / measured (°)",
      hostPlotHeight(sensorActuatorEl.value, 160, 72),
    ),
    { responsive: true, displayModeBar: false },
  );
}

/** Seeker-gate timeline (0 = open / tracking, 1 = gated). A gated seeker
 *  is not feeding LOS to guidance — a step-up before FOV lock loss. */
async function drawSeekerGate(): Promise<void> {
  if (!chartPageVisible("sensor")) return;
  if (!seekerGateEl.value) return;
  const P = await ensurePlotly();
  if (bothEmpty.value) {
    purgePlotHost(seekerGateEl.value);
    return;
  }
  const dataset = firstTraceDataset();
  const series = dataset
    ? traceScalarSeries(dataset, (s) => (s.nav.seeker_gated ? 1 : 0))
    : { t: [], v: [] };
  if (series.t.length === 0) {
    await drawNoSeries(
      P,
      seekerGateEl.value,
      "seeker gate",
      hostPlotHeight(seekerGateEl.value, 160, 72),
    );
    return;
  }
  const trace = {
    x: series.t,
    y: series.v,
    type: "scatter",
    mode: "lines",
    line: { color: "#c4a3a3", width: 2, shape: "hv" },
    hovertemplate: "%{x:.1f}s · gate %{y}<extra></extra>",
    name: "seeker gated",
  } as unknown as PlotlyTypes.Data;
  const layout = miniLayout(
    "seeker gate",
    hostPlotHeight(seekerGateEl.value, 160, 72),
  );
  layout.yaxis = { ...layout.yaxis, range: [-0.1, 1.1], dtick: 1 };
  await P.react(seekerGateEl.value, [trace], layout, {
    responsive: true,
    displayModeBar: false,
  });
}

const CHART_DRAWERS: Readonly<Record<ChartId, () => Promise<void>>> = {
  "range-altitude": drawMain,
  "trajectory-3d": draw3dTrajectory,
  accel: drawAccel,
  attitude: drawAttitude,
  omega: drawOmega,
  fins: drawFins,
  guidance: drawGuidance,
  control: drawControl,
  "actuator-trace": drawActuatorTrace,
  "nav-health": drawNavHealth,
  "controller-diag": drawControllerDiagnostics,
  margins: drawMargins,
  environment: drawEnv,
  "aero-coeff": drawAeroCoeffs,
  "body-loads": drawBodyLoads,
  "los-rate": drawLosRate,
  zem: drawZem,
  tgo: drawTimeToGo,
  closing: drawClosing,
  "min-range": drawMinRange,
  "los-rejections": drawLosRejections,
  "program-timeline": drawProgramTimeline,
  "seeker-los": drawSeekerLos,
  "target-accel": drawTargetAccelEst,
  "sensor-actuator": drawSensorActuator,
  "seeker-gate": drawSeekerGate,
  "mission-reference-channel": drawMissionReferenceChannel,
  "mission-runtime-lateral": drawMissionRuntimeLateral,
  "mission-runtime-control": drawMissionRuntimeControl,
};

async function drawVisibleCharts(): Promise<void> {
  const drawRevision = ++visibleChartDrawRevision;
  purgeHiddenPlotRoots();
  if (displayMode.value !== "charts") {
    focusedChartRenderRevision += 1;
    if (focusPlotEl.value && livePlotHosts.has(focusPlotEl.value)) {
      purgePlotHost(focusPlotEl.value);
    }
    focusedChartId.value = null;
    focusedLayerIds.value = [];
    return;
  }

  const visibleCharts = CHART_DEFINITIONS.filter(chartDefinitionVisible);
  await Promise.all(
    visibleCharts.map(async (chart) => {
      await CHART_DRAWERS[chart.id]();
      const host = chart.host.value;
      const rendered = host as unknown as PlotlyTypes.PlotlyHTMLElement | null;
      if (!host) return;
      if (!rendered?.data) {
        forgetPlotHost(host);
        return;
      }
      if (
        drawRevision !== visibleChartDrawRevision ||
        !chartDefinitionVisible(chart)
      ) {
        if (!chartDefinitionVisible(chart)) purgePlotHost(host);
        return;
      }
      markPlotHostLive(host);
    }),
  );
  if (drawRevision !== visibleChartDrawRevision) {
    purgeHiddenPlotRoots();
    return;
  }
  purgeHiddenPlotRoots();
  await syncCursorVisualsAfterDraw();
}

onMounted(() => {
  window.addEventListener("keydown", onWindowKeydown);
  window.addEventListener("resize", measureAnalysisLayout);
  void nextTick(() => {
    measureAnalysisLayout();
    if (typeof ResizeObserver !== "undefined" && chartAnalysisLayoutEl.value) {
      analysisLayoutResizeObserver = new ResizeObserver(([entry]) => {
        const width = entry?.contentRect.width ?? 0;
        analysisViewportWidthPx.value = window.innerWidth;
        analysisLayoutWidthPx.value = width > 0 ? width : window.innerWidth;
      });
      analysisLayoutResizeObserver.observe(chartAnalysisLayoutEl.value);
    }
  });
  resetCanvasChartScroll();
  void drawVisibleCharts();
});

function resetCanvasChartScroll(): void {
  if (!isCanvasChrome.value) return;
  void nextTick(() => {
    if (chartPrimaryWorkspaceEl.value) {
      chartPrimaryWorkspaceEl.value.scrollTop = 0;
    }
  });
}

watch(
  () => [displayMode.value, activeChartPage.value] as const,
  ([mode], [previousMode]) => {
    if (mode !== "charts") return;
    if (previousMode !== "charts") mobileAnalysisExpanded.value = false;
    resetCanvasChartScroll();
  },
  { flush: "post" },
);

watch(
  () => [linkedCursor.cursorTimeS.value, linkedCursor.pinned.value] as const,
  ([timeS, pinned]) => {
    if (
      !pinned ||
      timeS === null ||
      (activeEngineeringEventId.value !== null &&
        !engineeringEventResult.value.events.some(
          (event) =>
            event.id === activeEngineeringEventId.value &&
            event.timeS === timeS,
        ))
    ) {
      activeEngineeringEventId.value = null;
    }
    scheduleCursorVisualUpdate();
  },
  { flush: "post" },
);

watch(
  () => selectedRange.value,
  () => {
    scheduleCursorVisualUpdate();
  },
  { flush: "post" },
);

watch(
  () =>
    [
      lab.referenceTrajectory,
      lab.currentTrajectory,
      lab.missionReference,
      lab.missionReferenceLoading,
      lab.missionReferenceError,
      errorMessage.value,
      displayMode.value,
      activeChartPage.value,
      activeMissionReferenceChannelId.value,
    ] as const,
  async () => {
    await drawVisibleCharts();
    if (displayMode.value === "charts" && focusedChartId.value !== null) {
      await renderFocusedChart();
    }
  },
  { flush: "post" },
);

// J-MARGINS-MIGRATE (B.1b) — repaint the margins band when the shared
// sweep result lands (the card may compute it while this page is
// visible) and when its v-show host first binds.
watch(
  () => [marginsSweep.result.value, marginsEl.value] as const,
  () => {
    if (displayMode.value === "charts") void drawVisibleCharts();
  },
  { flush: "post" },
);

// J-MARGINS-MIGRATE §F.canvas — repaint the guidance chart when the
// Accel Saturation card publishes a (new) vehicle authority so the
// |a_cmd| vs n_available band appears without requiring a new run.
watch(
  () => saturationAuthority.nAvailableG.value,
  () => {
    if (displayMode.value === "charts") void drawVisibleCharts();
  },
  { flush: "post" },
);

watch(
  selectedGuidanceCommandDomain,
  () => {
    if (displayMode.value === "charts") void drawVisibleCharts();
  },
  { flush: "post" },
);

// J-GNC-UI-05 §5.9 — repaint when the SET of published diagnosis onsets
// changes, so the severity rules + projected trajectory marks track the run's
// own subsystem report. Keyed on the marker identity string rather than the
// array so an identical report re-emitted by a store refresh does not force a
// full Plotly redraw. The moving cursor is deliberately NOT a trigger here: it
// has its own incremental shape/trace path in `syncCursorOnHost`.
watch(
  diagnosisMarkerKey,
  () => {
    if (displayMode.value === "charts") void drawVisibleCharts();
  },
  { flush: "post" },
);

// J-MARGINS-MIGRATE (E.1 client path) — after a run lands, re-sweep on
// the trajectory's ACTUAL (Mach(t), altitude(t)) pairs so the margins
// stop being a fixed-altitude estimate (Rule #34 — q̄ = f(Mach, alt)
// jointly). Downsampled to ≤12 points; dedupe happens in the
// composable via the request fingerprint.
watch(
  () => lab.currentTrajectory,
  (traj) => {
    const inputs = marginsSweep.lastInputs.value;
    if (!traj || !inputs) return;
    const samples = traj.samples as TelemetrySample[];
    const stride = Math.max(1, Math.floor(samples.length / 12));
    const pts: [number, number][] = [];
    for (let i = 0; i < samples.length; i += stride) {
      const s = samples[i]!;
      if (typeof s.mach !== "number" || !Number.isFinite(s.mach)) continue;
      if (s.mach < 0.1) continue; // sub-incompressible — no linearisation
      const altM = s.alt_msl_m ?? s.alt;
      if (!Number.isFinite(altM) || altM < 0) continue;
      pts.push([s.mach, altM]);
    }
    if (pts.length < 2) return;
    void marginsSweep.runSweep({ ...inputs, flightPoints: pts });
  },
  { flush: "post" },
);

// Structural backstop for the v-if-gated mini-chart hosts: the
// `bothEmpty` flag flipping from true ⇒ false inserts new DOM nodes
// (3D hero + accel + attitude + omega + fins + env) that the template
// `ref`s only bind to AFTER the render pass. Vue's default watcher
// flush is `'pre'` (runs BEFORE the commit) — the refs would still be
// null. `flush: 'post'` waits for the commit so every host ref is
// guaranteed to hold the freshly-mounted node. Then we repaint once
// so the chart band catches up even if the dataset itself didn't
// change in that tick. This is the Rule #94 "every operator-facing
// surface paints once data is available" guarantee for the CHARTS
// band.
watch(
  () => CHART_DEFINITIONS.map((chart) => chart.host.value),
  () => {
    if (displayMode.value === "charts") void drawVisibleCharts();
  },
  { flush: "post" },
);

onBeforeUnmount(() => {
  focusedChartRenderRevision += 1;
  window.removeEventListener("keydown", onWindowKeydown);
  window.removeEventListener("resize", measureAnalysisLayout);
  analysisLayoutResizeObserver?.disconnect();
  analysisLayoutResizeObserver = null;
  analysisResizeActive = false;
  alertsResizeActive = false;
  if (plotLifecycleAnimationFrame !== null) {
    if (window.cancelAnimationFrame) {
      window.cancelAnimationFrame(plotLifecycleAnimationFrame);
    } else {
      window.clearTimeout(plotLifecycleAnimationFrame);
    }
    plotLifecycleAnimationFrame = null;
  }
  pendingLifecycleResizeHosts.clear();
  cursorVisualFrameRequested = false;
  if (!plotly) return;
  const hosts = new Set<HTMLDivElement>([
    ...CHART_DEFINITIONS.flatMap((chart) =>
      chart.host.value ? [chart.host.value] : [],
    ),
    ...(focusPlotEl.value ? [focusPlotEl.value] : []),
  ]);
  for (const host of hosts) purgePlotHost(host);
});
</script>

<template>
  <!--
    Borderless / airy layout per the approved v6 mockup
    (`docs/design/gnc-redesign/01-gnc-live-lab-stage3.png`). Spacing +
    hairlines, no boxes around elements (AGENTS.md §13.3 — "no
    bricks").
  -->
  <section
    ref="panelRootEl"
    :class="
      showPanelChrome
        ? 'relative space-y-4'
        : 'relative flex h-full min-h-0 min-w-0 flex-col gap-1 overflow-hidden'
    "
    data-rule94-surface="gnc-live-comparison"
    :data-plotly-live-root-budget="GNC_LIVE_PLOT_ROOT_BUDGET"
    :data-plotly-live-roots="livePlotRootCount"
    :data-plotly-point-budget="GNC_PLOTLY_POINT_BUDGET"
  >
    <!-- ── Header ───────────────────────────────────────────────── -->
    <header
      v-if="showPanelChrome"
      class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2"
    >
      <h3
        class="text-3xs font-medium uppercase tracking-wide text-text-secondary"
      >
        {{ t("gncLiveLab.header") }}
      </h3>

      <div
        class="flex flex-wrap items-center justify-end gap-x-3 gap-y-2"
        data-testid="gnc-live-header-controls"
      >
        <div
          :class="[
            'inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-3xs font-medium',
            labVerdictClass,
          ]"
          :data-verdict="labVerdict.kind"
          :title="labVerdict.detail"
          data-testid="gnc-live-verdict"
        >
          <span
            class="h-1.5 w-1.5 rounded-full bg-current"
            aria-hidden="true"
          />
          <span>{{ labVerdict.label }}</span>
          <span class="hidden font-normal opacity-75 md:inline">{{
            labVerdict.detail
          }}</span>
        </div>

        <!--
          J-GNC-LIVE-LAB.TELEM-REF — reference-source picker.

          Two operator paths from one inline control block:
            1. Click "From MCAP" → opens the picker dialog.
            2. Click reset arrow (visible only when source=telemetry) →
               flips back to naked simulated and re-runs the reference.

          Rule #36: the source label (left of the buttons) is the same
          provenance string the operator sees in the chart legend —
          single source of truth.

          Rule #88: the source tag sits in the SAME header band as the
          chart KPIs below, well within the 200 px proximity budget for
          a disclosure.
        -->
        <div
          class="flex items-center gap-2 text-3xs"
          data-testid="gnc-live-source-picker"
        >
          <span class="text-text-muted" aria-label="reference-source-label">
            {{ t("gncLiveLab.sourcePickerLabel") }}:
          </span>
          <span
            v-if="lab.referenceSource === 'telemetry'"
            class="rounded border border-accent/40 bg-accent/10 px-2 py-0.5 font-medium text-accent"
            :title="lab.referenceLabel"
            data-testid="gnc-live-source-badge"
            data-source="telemetry"
          >
            {{ t("gncLiveLab.sourceTelemetryShort") }} ·
            <span class="font-normal opacity-80">{{ lab.referenceLabel }}</span>
          </span>
          <span
            v-else
            class="rounded border border-line bg-graphite-deeper px-2 py-0.5 text-text-secondary"
            data-testid="gnc-live-source-badge"
            data-source="sim_naked"
          >
            {{ t("gncLiveLab.sourceSimNaked") }}
          </span>

          <button
            v-if="lab.referenceSource === 'telemetry'"
            type="button"
            class="inline-flex items-center gap-1 rounded border border-line px-2 py-0.5 text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50"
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
            class="inline-flex items-center gap-1 rounded border border-line px-2 py-0.5 text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="lab.loadingReference"
            :title="t('gncLiveLab.sourceChange')"
            data-testid="gnc-live-source-open-picker"
            @click="pickerOpen = true"
          >
            <Database :size="11" :stroke-width="1.5" />
            {{ t("gncLiveLab.sourceTelemetry") }}
          </button>
        </div>

        <!-- J-GNC-LIVE-LAB.MANUAL-RUN — operator controls whether draft
             edits immediately trigger /api/runs or queue until Run. -->
        <div
          class="flex items-center gap-2 text-3xs"
          data-testid="gnc-run-mode-controls"
        >
          <span class="text-text-muted"
            >{{ t("gncLiveLab.runModeLabel") }}:</span
          >
          <div
            class="inline-flex overflow-hidden rounded border border-line"
            role="group"
            :aria-label="t('gncLiveLab.runModeLabel')"
          >
            <button
              type="button"
              class="px-2 py-0.5 transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
              :class="
                lab.autoRunCurrent
                  ? 'bg-accent text-graphite-deeper'
                  : 'bg-graphite-deeper text-text-secondary hover:bg-line/40 hover:text-text-primary'
              "
              :aria-pressed="lab.autoRunCurrent"
              data-testid="gnc-run-mode-auto"
              @click="lab.setAutoRunCurrent(true)"
            >
              {{ t("gncLiveLab.runModeAuto") }}
            </button>
            <button
              type="button"
              class="border-l border-line px-2 py-0.5 transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
              :class="
                !lab.autoRunCurrent
                  ? 'bg-accent text-graphite-deeper'
                  : 'bg-graphite-deeper text-text-secondary hover:bg-line/40 hover:text-text-primary'
              "
              :aria-pressed="!lab.autoRunCurrent"
              data-testid="gnc-run-mode-manual"
              @click="lab.setAutoRunCurrent(false)"
            >
              {{ t("gncLiveLab.runModeManual") }}
            </button>
          </div>
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded border border-line px-2 py-0.5 text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="lab.runningCurrent || !lab.pendingCurrentRun"
            :title="
              lab.pendingCurrentRun
                ? t('gncLiveLab.runCurrent')
                : t('gncLiveLab.runCurrentNoPending')
            "
            data-testid="gnc-run-current-now"
            @click="lab.runPendingCurrent()"
          >
            <Play :size="11" :stroke-width="1.6" />
            {{ t("gncLiveLab.runCurrent") }}
          </button>

          <!-- M6 (J-GNC-LIVE-LAB.RUN-BUDGET) — session run-budget meter.
               Sits beside the Auto/Manual toggle (Rule #88 disclosure
               proximity) so the operator SEES that auto-mode editing
               spends heavy backend runs (Rule #94 + #13). The superseded
               badge only appears when the edit pace outran the backend —
               an honest throttle hint, not a fabricated alarm. -->
          <span
            class="inline-flex items-center gap-1 text-text-muted tabular-nums"
            :title="t('gncLiveLab.runBudgetTooltip')"
            data-testid="gnc-run-budget"
          >
            <Gauge :size="11" :stroke-width="1.5" />
            <span class="sr-only">{{ t("gncLiveLab.runBudgetLabel") }}:</span>
            {{ lab.currentRunCount }}
          </span>
          <span
            v-if="lab.currentRunSuperseded > 0"
            class="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-amber-300 tabular-nums"
            :title="
              t('gncLiveLab.runBudgetSupersededTooltip', {
                count: lab.currentRunSuperseded,
              })
            "
            role="status"
            data-testid="gnc-run-budget-superseded"
          >
            <AlertTriangle :size="10" :stroke-width="1.6" />
            {{
              t("gncLiveLab.runBudgetSuperseded", {
                count: lab.currentRunSuperseded,
              })
            }}
          </span>
        </div>
      </div>
    </header>

    <!-- MCAP picker dialog (mounted in the panel so the picker can
         access the comparison store via composition without prop
         drilling through the layout). The cockpit shell owns this
         control when the panel is hosted as a chart canvas. -->
    <McapReferencePicker
      v-if="showPanelChrome"
      :open="pickerOpen"
      @close="onPickerClose"
      @loaded="onPickerLoaded"
    />

    <!-- ── Result view switch — charts or exact numeric data ────────
         J-GNC-NAV-COLLAPSE: in cockpit (canvas) chrome this toggle now lives
         on the chart-tab row, so the standalone header row is rendered only in
         full-page chrome where there is no tab strip to host it. -->
    <div
      v-if="showPanelChrome"
      class="flex flex-wrap items-center justify-between gap-2"
      data-testid="gnc-results-display-mode"
    >
      <span
        class="text-3xs font-medium uppercase tracking-wide text-text-muted"
      >
        {{ t("gncLiveLab.resultsTitle") }}
      </span>
      <div class="flex flex-wrap items-center justify-end gap-1.5">
        <div
          class="inline-flex overflow-hidden rounded border border-line/70 bg-graphite-deeper"
          role="group"
          :aria-label="t('gncLiveLab.displayMode')"
        >
          <button
            type="button"
            class="inline-flex items-center gap-1.5 px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :class="
              displayMode === 'charts'
                ? 'bg-accent text-graphite-deeper'
                : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
            "
            :aria-pressed="displayMode === 'charts'"
            data-testid="gnc-display-charts"
            @click="displayMode = 'charts'"
          >
            <LineChart :size="12" :stroke-width="1.7" />
            {{ t("gncLiveLab.displayCharts") }}
          </button>
          <button
            type="button"
            class="-ms-px inline-flex items-center gap-1.5 border-s border-line/70 px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :class="
              displayMode === 'data'
                ? 'bg-accent text-graphite-deeper'
                : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
            "
            :aria-pressed="displayMode === 'data'"
            data-testid="gnc-display-data"
            @click="displayMode = 'data'"
          >
            <Table2 :size="12" :stroke-width="1.7" />
            {{ t("gncLiveLab.displayData") }}
          </button>
          <button
            type="button"
            class="-ms-px inline-flex items-center gap-1.5 border-s border-line/70 px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :class="
              displayMode === 'explore'
                ? 'bg-accent text-graphite-deeper'
                : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
            "
            :aria-pressed="displayMode === 'explore'"
            data-testid="gnc-display-explore"
            @click="displayMode = 'explore'"
          >
            <ScatterChart :size="12" :stroke-width="1.7" />
            {{ t("gncLiveLab.displayExplore") }}
          </button>
        </div>
      </div>
    </div>

    <!-- ── Diff strip — Miss + Apogee (slice 1.B MVP) ───────────── -->
    <div
      v-if="showPanelChrome"
      class="flex flex-wrap items-baseline gap-x-8 gap-y-3"
    >
      <div class="space-y-0.5">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ missLabel }}
        </div>
        <div
          class="font-display text-lg font-light tabular-nums text-text-primary"
          data-kpi="miss"
        >
          {{ missText }}
        </div>
      </div>
      <div class="space-y-0.5">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("gncLiveLab.apogee") }}
        </div>
        <div
          class="font-display text-lg font-light tabular-nums text-text-primary"
          data-kpi="apogee"
        >
          {{ apogeeText }}
        </div>
      </div>
    </div>

    <!--
      Canvas layout contract: decision context is supporting material, never
      the primary viewport. In the fixed-height cockpit it therefore owns one
      bounded scroll region; in full chrome `contents` preserves the existing
      document flow. Keeping every supporting surface inside this boundary
      prevents a newly-added gate or alert stack from collapsing the
      Charts/Data workspace again.
    -->
    <div
      :class="
        showPanelChrome
          ? 'contents'
          : 'max-h-28 min-h-0 shrink-0 space-y-2 overflow-x-hidden overflow-y-auto overscroll-contain pe-1 [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-gutter:stable] [scrollbar-width:thin]'
      "
      :data-scroll-owner="showPanelChrome ? undefined : 'decision-context'"
      :data-layout-contract="
        showPanelChrome ? 'document-flow' : 'bounded-supporting-context'
      "
      :aria-label="showPanelChrome ? undefined : t('gncLiveLab.resultsTitle')"
      :tabindex="showPanelChrome ? undefined : 0"
      data-testid="gnc-decision-context"
    >
      <!-- ── J-GNC-FP §6.5 — effective guidance program (flight phase vs step) ── -->
      <!--
        Shows the REAL flight phase SEPARATELY from the active guidance step so
        the operator never conflates "where the rocket is" with "which authored
        step drives". Rendered only when the run carried a program (Rule #36 —
        open-loop runs have no summary, so no empty box).
      -->
      <GuidanceProgramEffectivePanel
        v-if="
          isCanvasChrome
            ? Boolean(lab.currentTrajectory)
            : Boolean(lab.currentTrajectory?.meta?.guidanceProgramEffective)
        "
        :effective="lab.currentTrajectory?.meta?.guidanceProgramEffective"
        :trace="lab.currentTrajectory?.gncTrace"
        :cursor-time-s="cursorPinned ? linkedCursor.cursorTimeS.value : null"
        :compact="isCanvasChrome"
      >
        <template v-if="isCanvasChrome" #actions>
          <button
            ref="alertsInspectorTriggerEl"
            type="button"
            :class="[
              'inline-flex h-8 min-w-0 max-w-[25rem] items-center gap-1.5 rounded border px-2 text-xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
              alertSummaryToneClass,
            ]"
            :aria-expanded="alertsInspectorOpen"
            aria-controls="gnc-alerts-inspector"
            :aria-label="alertsTriggerAccessibleSummary"
            :title="alertsTriggerAccessibleSummary"
            :data-alert-tone="highestAlertSeverity ?? 'clear'"
            data-testid="gnc-alerts-inspector-trigger"
            @click="toggleAlertsInspector"
          >
            <AlertTriangle
              v-if="operatorAlerts.length > 0"
              :size="13"
              :stroke-width="1.8"
              class="shrink-0"
              aria-hidden="true"
            />
            <Bell
              v-else
              :size="13"
              :stroke-width="1.8"
              class="shrink-0"
              aria-hidden="true"
            />
            <span class="shrink-0">{{
              t("gncLiveLab.alertHierarchy.title")
            }}</span>
            <span
              class="shrink-0 font-mono tabular-nums"
              data-testid="gnc-alerts-trigger-count"
            >
              {{ operatorAlerts.length }}
            </span>
            <span
              v-if="highestAlertSeverity"
              class="shrink-0 border-s border-current/25 ps-1.5 font-medium"
              data-testid="gnc-alerts-trigger-severity"
            >
              {{ highestAlertSeverityLabel }}
            </span>
            <span
              v-if="highestOperatorAlert"
              class="hidden min-w-0 truncate text-start font-normal opacity-80 min-[1600px]:inline"
              data-testid="gnc-alerts-trigger-message"
            >
              {{ highestOperatorAlert.message }}
            </span>
          </button>
        </template>
      </GuidanceProgramEffectivePanel>

      <!-- ── J-FRG (Phase 3) — Fused Reserve execution identity (proven from the
           runner trace + core read-back, not the request; Rule #36 gates it to
           fused_reserve runs) ── -->
      <FrgExecutionCard
        v-if="runtimeFrgExecution"
        :frg-execution="runtimeFrgExecution"
      />

      <!-- ── J-GNC-UI-05 §5.12 — severity-ordered alert hierarchy ── -->
      <GncAlertHierarchy
        v-if="
          showPanelChrome && lab.currentTrajectory && operatorAlerts.length > 0
        "
        :alerts="operatorAlerts"
        @alert-activate="onAlertActivate"
      />

      <!-- ── J-GNC-UI-05 §5.10 — readiness sequence (before-run gates) ── -->
      <GncReadinessSequence
        v-if="props.activeWorkMode === 'readiness'"
        :gates="readinessGates"
        class="ring-1 ring-accent/30"
      />

      <div
        v-if="lab.missionReferenceLoading"
        class="flex items-center gap-2 rounded border border-line/60 bg-graphite-deeper/40 px-2 py-1 text-2xs text-text-secondary"
        role="status"
        data-testid="gnc-mission-reference-loading"
      >
        <Loader2
          :size="11"
          class="animate-spin text-accent"
          aria-hidden="true"
        />
        {{ t("gncLiveLab.missionReference.loading") }}
      </div>
      <div
        v-else-if="lab.missionReferenceError"
        class="flex items-start gap-2 rounded border border-danger/45 bg-danger/[0.08] px-2 py-1 text-2xs text-danger"
        role="alert"
        data-testid="gnc-mission-reference-error"
      >
        <AlertTriangle :size="11" class="mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          {{ t("gncLiveLab.missionReference.loadError") }}
          <span class="opacity-75"
            >({{ lab.missionReferenceError.message }})</span
          >
        </span>
      </div>
      <div
        v-else-if="lab.missionReference"
        class="flex flex-wrap items-center gap-x-3 gap-y-1 rounded border border-warning/35 bg-warning/[0.06] px-2 py-1 text-2xs"
        data-testid="gnc-mission-reference-provenance"
        data-source="mission-reference"
      >
        <span class="font-medium text-warning">
          {{ t("gncLiveLab.missionReference.active") }} ·
          <span class="font-mono">{{ lab.missionReference.shortHash }}</span>
        </span>
        <span class="font-mono text-text-muted">
          {{ t("gncLiveLab.missionReference.source") }}
          {{ lab.missionReference.identity.sourceArtifactSha256.slice(0, 8) }}
        </span>
        <span class="font-mono text-text-muted">
          {{ t("gncLiveLab.missionReference.mission") }}
          {{
            lab.missionReference.identity.missionSolveRequestSha256.slice(0, 8)
          }}
        </span>
      </div>

      <!-- ── Status banner (loading + error + empty) ────────────────── -->
      <!--
      M4 — the error banner is now a COMPACT INLINE strip that coexists
      with the chart (Rule #94 operator decision-support). The chart
      itself is gated by `bothEmpty` (no data to draw) rather than
      `errorMessage` (an error on the current run shouldn't hide a
      still-valid reference). Rule #13 fail-loud is honoured: the
      banner is role="alert" + the error detail is visible. Rule #36
      is honoured: `bothEmpty` still hides the chart when there's
      genuinely nothing to show.
    -->
      <div
        v-if="errorMessage"
        class="flex items-center gap-2 rounded border border-danger/40 bg-danger/[0.08] px-2 py-1 text-2xs text-danger"
        role="alert"
        data-state="error"
        data-testid="gnc-live-error-banner"
      >
        <AlertTriangle :size="11" :stroke-width="1.5" aria-hidden="true" />
        <span class="min-w-0 flex-1 truncate">
          {{ t("gncLiveLab.error") }}
          <span class="opacity-70">({{ errorMessage }})</span>
        </span>
        <button
          v-if="errorSectionId"
          type="button"
          class="shrink-0 rounded border border-danger/40 px-1.5 py-0.5 text-2xs font-medium transition-colors hover:bg-danger/15 focus:outline-none focus-visible:ring-1 focus-visible:ring-danger"
          :data-testid="`gnc-live-error-goto-${errorSectionId}`"
          :title="errorFieldPath ?? undefined"
          @click="emit('gotoSection', errorSectionId)"
        >
          {{ t("gncLiveLab.errorGoToField") }}
        </button>
      </div>
      <div
        v-else-if="plotDataEmpty && !lab.runningReference"
        class="text-2xs text-text-tertiary"
        data-state="empty"
      >
        {{ t("gncLiveLab.empty") }}
      </div>
      <!--
      M5 (J-GNC-LIVE-LAB.RUN-PROGRESS) — real progress indicator. Pre-fix
      this was a static text line driven by a binary `running` flag: an
      operator could not tell a healthy 2 s run from a 30 s stall (no
      counter, no liveness signal). Now: an animated spinner + a wall-clock
      elapsed counter (climbs in real time during the blocking run) + a
      stall hint past the threshold (turns amber). The seconds span is
      `aria-hidden` so the ~10 Hz update doesn't spam screen readers; the
      container `role="status"` + the once-changing stall hint are
      announced (Rule #94 decision-support + Rule #36 — real wall-clock, no
      fabricated %). Live sim-phase ("boost…coast…terminal") is NOT shown:
      the closed-loop WS path is post-hoc replay (app.py:4829), so a phase
      would only flash through after the compute — misleading.
    -->
      <div
        v-else-if="lab.runningReference || lab.runningCurrent"
        class="flex items-center gap-1.5 text-2xs"
        :class="lab.runStalled ? 'text-warning' : 'text-text-tertiary'"
        role="status"
        data-state="running"
        :data-stalled="lab.runStalled ? 'true' : 'false'"
        data-testid="gnc-live-running-indicator"
      >
        <Loader2
          :size="11"
          :stroke-width="1.5"
          class="shrink-0 animate-spin"
          aria-hidden="true"
        />
        <span>
          {{
            lab.runningReference
              ? t("gncLiveLab.runningReference")
              : t("gncLiveLab.runningCurrent")
          }}
        </span>
        <span
          class="tabular-nums opacity-80"
          aria-hidden="true"
          data-testid="gnc-live-running-elapsed"
        >
          {{ t("gncLiveLab.runningElapsed", { seconds: runElapsedLabel }) }}
        </span>
        <span
          v-if="lab.runStalled"
          class="opacity-90"
          data-testid="gnc-live-running-stalled"
        >
          · {{ t("gncLiveLab.runningStalled") }}
        </span>
      </div>

      <div
        v-if="
          runWarnings.length > 0 ||
          runEndStateCards.length > 0 ||
          faultInjectionReport
        "
        :class="
          showPanelChrome
            ? 'space-y-2'
            : 'flex shrink-0 flex-wrap items-center gap-1.5 overflow-hidden'
        "
        data-testid="gnc-live-disclosure-row"
      >
        <!-- ── Run advisories (Fajwa #1 — non-blocking warnings) ──────── -->
        <!--
        Rule #13 fail-loud: backend `RunResponse.warnings[]` from BOTH
        the reference + current run (e.g. dt-adequacy or duration-cap
        truncation) surface here instead of being dropped. The banner
        self-hides when there are none (Rule #23 reuse of the Stage 4
        component).
      -->
        <RunWarningsBanner
          :warnings="runWarnings"
          summary-card
          :compact="isCanvasChrome"
        />

        <!--
        J-GNC-FAULT-CHIP — this card is a sibling of the advisories and
        run-end-state chips inside `gnc-live-disclosure-row`, and that row is
        `flex … items-center … overflow-hidden`. A multi-line block here made
        the row grow to ITS height while the single-line chips floated centred
        beside it (reading as if a popover were covering them), and anything
        past the row got clipped with no indication — a silent-truncation
        hazard on Rule #13 evidence. In cockpit chrome the card now honours the
        same `h-7` chip contract as its siblings, so the row cannot be driven
        past chip height and nothing can be clipped away. The per-fault entries
        move behind an explicit disclosure: detail appears when the operator
        asks for it, never unbidden over live content.
      -->
        <section
          v-if="faultInjectionVerdict"
          :class="[
            showPanelChrome
              ? 'rounded border px-2.5 py-2 text-3xs'
              : 'inline-flex h-7 max-w-full shrink-0 items-center gap-1.5 rounded-md border px-2 text-[10px]',
            faultInjectionVerdict.tone === 'armed'
              ? 'border-amber-500/30 bg-amber-500/10'
              : 'border-line/70 bg-graphite-deeper/45',
          ]"
          data-section="fault-injection-result"
          :data-fault-tone="faultInjectionVerdict.tone"
        >
          <component
            :is="showPanelChrome ? 'h4' : 'span'"
            :class="[
              'shrink-0 uppercase tracking-wide',
              showPanelChrome ? 'font-semibold' : 'text-text-tertiary',
              faultInjectionVerdict.tone === 'armed' && showPanelChrome
                ? 'text-amber-600'
                : '',
            ]"
          >
            {{ t("gncLiveLab.faultReportTitle") }}
          </component>
          <p
            :class="
              showPanelChrome
                ? 'mt-1 text-text-secondary'
                : 'min-w-0 truncate text-text-secondary'
            "
            data-testid="fault-report-summary"
          >
            {{ faultInjectionVerdict.summary }}
          </p>
          <details
            v-if="(faultInjectionReport?.entries.length ?? 0) > 0"
            :open="showPanelChrome"
            :class="showPanelChrome ? 'mt-1' : 'relative shrink-0'"
            data-testid="fault-report-entries"
          >
            <summary
              class="cursor-pointer list-none text-text-tertiary underline decoration-dotted underline-offset-2 transition-colors hover:text-text-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            >
              {{
                t("gncLiveLab.faultReportEntries", {
                  n: faultInjectionReport?.entries.length ?? 0,
                })
              }}
            </summary>
            <ul
              :class="
                showPanelChrome
                  ? 'mt-1 space-y-0.5 font-mono text-text-tertiary'
                  : 'absolute end-0 top-full z-50 mt-1 max-h-64 w-[min(32rem,calc(100vw-2rem))] space-y-0.5 overflow-y-auto rounded-md border border-line bg-graphite-deeper p-2 font-mono shadow-lg'
              "
            >
              <li
                v-for="entry in faultInjectionReport?.entries ?? []"
                :key="entry.path"
                :data-fault-status="entry.effect_status"
              >
                <span
                  >{{ entry.path }} —
                  {{ t(`gncLiveLab.faultStatus.${entry.effect_status}`) }}</span
                >
                <span class="ml-2 text-text-muted" data-fault-lifecycle>
                  {{
                    t("gncLiveLab.faultLifecycle", {
                      window: entry.window_entered ? "✓" : "—",
                      fired: entry.fired ? "✓" : "—",
                      consumed: entry.consumed ? "✓" : "—",
                      state: entry.state_changed ? "✓" : "—",
                      trajectory:
                        entry.trajectory_changed == null
                          ? "?"
                          : entry.trajectory_changed
                            ? "✓"
                            : "—",
                    })
                  }}
                </span>
              </li>
            </ul>
          </details>
        </section>

        <!-- ── Run end-state disclosure (Rule #36 + #94) ──────────────── -->
        <section
          v-if="runEndStateCards.length > 0"
          :class="
            showPanelChrome
              ? 'space-y-2'
              : 'flex max-w-full shrink-0 items-center gap-1.5 overflow-hidden'
          "
          data-section="run-end-state"
        >
          <h4
            :class="
              showPanelChrome
                ? 'text-3xs font-medium uppercase tracking-wide text-text-secondary'
                : 'shrink-0 text-[10px] font-medium uppercase tracking-wide text-text-secondary'
            "
          >
            {{ t("gncLiveLab.endStateTitle") }}
          </h4>
          <div
            :class="
              showPanelChrome
                ? 'grid gap-2 sm:grid-cols-2'
                : 'flex min-w-0 flex-wrap items-center gap-1'
            "
          >
            <article
              v-for="card in runEndStateCards"
              :key="card.key"
              :class="[
                showPanelChrome
                  ? 'px-3 py-2'
                  : 'inline-flex h-7 max-w-[48rem] items-center gap-2 overflow-hidden px-2 py-0',
                'rounded-md border bg-graphite-deeper/45',
                {
                  'border-success/40 text-success': card.state === 'ok',
                  'border-warning/60 bg-warning/10 text-warning':
                    card.state === 'warn',
                  'border-danger/60 bg-danger/10 text-danger':
                    card.state === 'danger',
                },
              ]"
              :data-kind="card.kind"
              :data-run="card.key"
            >
              <div
                :class="
                  showPanelChrome
                    ? 'flex items-center justify-between gap-2 text-3xs'
                    : 'flex shrink-0 items-center gap-1.5 text-[10px]'
                "
              >
                <span
                  class="truncate uppercase tracking-wide text-text-tertiary"
                >
                  {{ card.label }}
                </span>
                <span class="font-medium">{{ card.title }}</span>
              </div>
              <p
                :class="
                  showPanelChrome
                    ? 'mt-1 text-2xs leading-relaxed text-text-secondary'
                    : 'min-w-0 truncate text-[10px] text-text-muted'
                "
              >
                {{ card.detail }}
              </p>
            </article>
          </div>
        </section>
      </div>

      <!-- J-ENV-MSIS Phase 5E — atmosphere sensitivity disclosure. Mounts only
         when the two compared runs flew through DIFFERENT climatology
         columns, so the operator never attributes an atmospheric Δ to the
         GNC stack (Rule #36 + #89 + #94). -->
      <div
        v-if="atmosphereSensitivity?.differs && !bothEmpty"
        class="rounded border border-warning/40 bg-warning/10 px-3 py-2 text-2xs text-warning"
        data-testid="gnc-atmosphere-sensitivity"
      >
        <div class="mb-0.5 font-medium">
          {{ t("gncLiveLab.atmoSensitivityTitle") }}
        </div>
        <p class="leading-relaxed text-text-secondary">
          {{ atmosphereSensitivityBody }}
        </p>
      </div>
    </div>

    <!-- ── Exact numeric result matrix — reference vs GNC ─────────── -->
    <div
      v-if="displayMode === 'data' && !bothEmpty"
      :class="
        showPanelChrome
          ? 'overflow-hidden rounded border border-line/50 bg-graphite-deeper/35'
          : 'min-h-0 flex-1 overflow-hidden rounded border border-line/40 bg-graphite-deeper/35'
      "
      data-section="gnc-result-data"
    >
      <div class="max-h-full overflow-auto">
        <table class="w-full min-w-[900px] border-collapse text-left text-2xs">
          <thead class="sticky top-0 z-10 bg-graphite-deeper/95">
            <tr
              class="border-b border-line/60 text-3xs uppercase tracking-wide text-text-muted"
            >
              <th class="px-3 py-2 font-medium">
                {{ t("gncLiveLab.resultsGroup") }}
              </th>
              <th class="px-3 py-2 font-medium">
                {{ t("gncLiveLab.resultsMetric") }}
              </th>
              <th class="px-3 py-2 text-right font-medium">
                {{ t("gncLiveLab.resultsReference") }}
              </th>
              <th class="px-3 py-2 text-right font-medium">
                {{ t("gncLiveLab.resultsGnc") }}
              </th>
              <th class="px-3 py-2 text-right font-medium">
                {{ t("gncLiveLab.resultsDelta") }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in resultRows"
              :key="row.key"
              class="border-b border-line/35 last:border-b-0"
              :data-result="row.key"
              :data-state="row.state"
            >
              <td
                class="px-3 py-2.5 text-3xs uppercase tracking-wide text-text-muted"
              >
                {{ row.group }}
              </td>
              <th class="px-3 py-2.5 font-medium text-text-secondary">
                {{ row.label }}
              </th>
              <td
                class="px-3 py-2.5 text-right font-display tabular-nums text-text-primary"
              >
                {{ row.reference }}
              </td>
              <td
                class="px-3 py-2.5 text-right font-display tabular-nums text-text-primary"
              >
                {{ row.current }}
              </td>
              <td
                :class="[
                  'px-3 py-2.5 text-right font-display tabular-nums',
                  {
                    'text-success': row.state === 'better',
                    'text-danger': row.state === 'worse',
                    'text-text-secondary': row.state === 'neutral',
                    'text-text-muted': row.state === 'missing',
                  },
                ]"
              >
                {{ row.delta }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ── Explore surface — ad-hoc signal plotting (peer of charts/data) ── -->
    <div
      v-show="displayMode === 'explore'"
      :class="
        showPanelChrome
          ? 'overflow-hidden rounded border border-line/50 bg-graphite-deeper/35 p-2'
          : 'min-h-0 flex-1 overflow-hidden rounded border border-line/40 bg-graphite-deeper/35 p-2'
      "
      data-section="gnc-result-explore"
    >
      <GncSignalExplorer
        :current="lab.currentTrajectory"
        :reference="lab.referenceTrajectory"
        :compact="isCanvasChrome"
      />
    </div>

    <!--
      Canvas layout contract: charts own the full primary flex budget. Desktop
      analysis is an inline-end overlay by default and becomes a grid sibling
      only after an explicit wide-screen pin. Tablet/mobile keeps the bounded
      bottom sheet. Full chrome retains the existing long-form document flow.
    -->
    <div
      v-show="displayMode === 'charts'"
      ref="chartAnalysisLayoutEl"
      :class="[
        showPanelChrome
          ? 'contents'
          : 'relative grid min-h-0 min-w-0 flex-1 grid-cols-[minmax(0,1fr)] gap-2 overflow-hidden',
        !showPanelChrome && canvasAnalysisDockVisible && !analysisDrawerDesktop
          ? 'grid-rows-[minmax(0,1fr)_auto]'
          : 'grid-rows-[minmax(0,1fr)]',
      ]"
      :style="analysisDrawerGridStyle"
      :data-analysis-layout="analysisDrawerLayoutMode"
      data-testid="gnc-chart-analysis-layout"
    >
      <div
        ref="chartPrimaryWorkspaceEl"
        :class="
          showPanelChrome
            ? 'contents'
            : 'flex min-h-0 min-w-0 flex-col gap-2 overflow-x-hidden overflow-y-auto overscroll-contain pb-2 pe-1 [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-gutter:stable] [scrollbar-width:thin]'
        "
        :data-scroll-owner="showPanelChrome ? undefined : 'canvas-charts'"
        data-layout-contract="minimum-height-scroll-stack"
        data-testid="gnc-chart-primary-workspace"
      >
        <!-- ── Chart host — main Range/Altitude (2D, primary signal) ── -->
        <div
          :class="
            showPanelChrome
              ? 'min-h-[280px] w-full space-y-1'
              : 'flex min-h-[14rem] w-full shrink-0 flex-col overflow-hidden rounded border border-line/55 bg-black/20 px-2 pt-1 shadow-[inset_0_1px_0_rgba(255,255,255,0.025)] lg:min-h-[16rem]'
          "
          :data-canvas-min-height="
            showPanelChrome ? undefined : 'range-altitude'
          "
          data-chart-card="range-altitude"
        >
          <GncChartCardHeader
            chart-id="range-altitude"
            :title="chartTitle('range-altitude')"
            :focus-label="focusLabel()"
            @focus="openChartFocus('range-altitude')"
          >
            <template #actions>
              <button
                v-if="canvasAnalysisDockVisible"
                ref="analysisDrawerTriggerEl"
                type="button"
                :class="[
                  'inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1 rounded border px-2 font-sans text-xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent xl:h-7 xl:min-w-0',
                  analysisDrawerTriggerClass,
                ]"
                :aria-expanded="
                  analysisDrawerDesktop
                    ? analysisDrawerOpen
                    : mobileAnalysisExpanded
                "
                aria-controls="gnc-analysis-dock-content"
                :aria-label="
                  t('gncLiveLab.analysisDrawerTriggerAria', {
                    summary: causalDiagnosisDrawerSummary,
                  })
                "
                :title="
                  t('gncLiveLab.analysisDrawerTriggerAria', {
                    summary: causalDiagnosisDrawerSummary,
                  })
                "
                :data-state="analysisDrawerLayoutMode"
                data-testid="gnc-analysis-drawer-trigger"
                @click="toggleAnalysisDrawer"
              >
                <PanelRightOpen
                  :size="14"
                  :stroke-width="1.8"
                  class="rtl:rotate-180"
                  aria-hidden="true"
                />
                <span class="hidden min-[1500px]:inline">
                  {{ t("gncLiveLab.analysisDrawerTrigger") }}
                </span>
                <span
                  class="min-w-4 font-mono text-[10px] tabular-nums"
                  data-testid="gnc-analysis-drawer-finding-count"
                >
                  {{ causalDiagnosisFindings.length }}
                </span>
              </button>
            </template>
          </GncChartCardHeader>
          <div
            ref="plotEl"
            class="min-h-0 w-full flex-1 overflow-hidden"
            data-plotly-host="gnc-live-range-altitude"
          />
        </div>

        <!-- ── Legend (inline, ≤200px from data — Rule #88 proximity) ── -->
        <div
          :class="
            showPanelChrome
              ? 'flex flex-wrap items-center gap-x-6 gap-y-1 text-3xs text-text-tertiary'
              : 'flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 text-3xs text-text-tertiary'
          "
        >
          <span class="flex items-center gap-1.5">
            <span class="inline-block h-px w-4 bg-accent" aria-hidden="true" />
            {{ t("gncLiveLab.legendCurrent") }}
          </span>
          <span class="flex items-center gap-1.5">
            <span
              class="inline-block h-px w-4"
              style="
                background: repeating-linear-gradient(
                  to right,
                  #8a929e 0 5px,
                  transparent 5px 8px
                );
              "
              aria-hidden="true"
            />
            {{ referenceDisplayLabel }}
          </span>
          <span
            v-if="lab.missionReference"
            class="flex items-center gap-1.5 text-warning"
          >
            <span
              class="inline-block h-px w-4"
              style="
                background: repeating-linear-gradient(
                  to right,
                  #e5b94b 0 7px,
                  transparent 7px 10px
                );
              "
              aria-hidden="true"
            />
            {{ t("gncLiveLab.missionReference.legend") }} ·
            <span class="font-mono">{{ lab.missionReference.shortHash }}</span>
          </span>
        </div>

        <!-- Full-page results: primary plot first, diagnosis directly after its legend. -->
        <GncSubsystemHealthChain
          v-if="showPanelChrome && lab.currentTrajectory?.meta?.subsystemHealth"
          :report="lab.currentTrajectory.meta.subsystemHealth"
          :cursor-time-s="linkedCursor.cursorTimeS.value"
          class="mt-3"
          @show-evidence="showSubsystemEvidence"
          @pin-time="pinDiagnosisOnset"
        />

        <div
          v-if="isCanvasChrome"
          class="flex shrink-0 items-center gap-2 border-y border-line/40 bg-graphite-deeper/35 px-1 py-1"
          data-testid="gnc-chart-toolbar"
        >
          <div
            v-if="!plotDataEmpty"
            class="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto"
            role="tablist"
            :aria-label="t('gncLiveLab.chartNavigation')"
            data-testid="gnc-chart-tabs"
          >
            <template v-for="(page, index) in orderedChartPages" :key="page">
              <span
                v-if="index === primaryChartPages.length"
                class="mx-1 h-4 w-px shrink-0 bg-line/60"
                aria-hidden="true"
                data-testid="gnc-chart-tabs-divider"
              />
              <button
                type="button"
                role="tab"
                :aria-selected="activeChartPage === page"
                :tabindex="activeChartPage === page ? 0 : -1"
                :data-testid="`gnc-chart-tab-${page}`"
                :data-preset-page="isPresetChartPage(page) ? 'true' : 'false'"
                :class="[
                  'h-7 shrink-0 rounded border px-2.5 text-[11px] transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
                  activeChartPage === page
                    ? 'border-accent/60 bg-accent/12 font-medium text-accent'
                    : isPresetChartPage(page)
                      ? 'border-transparent font-medium text-text-secondary hover:border-line/70 hover:bg-line/20 hover:text-text-primary'
                      : 'border-transparent font-normal text-text-tertiary hover:border-line/70 hover:bg-line/20 hover:text-text-secondary',
                ]"
                @click="selectChartPage(page)"
                @keydown="onChartTabKeydown($event, page)"
              >
                {{ t(`gncLiveLab.chartPage.${page}`) }}
              </button>
            </template>
          </div>
          <div v-else class="min-w-0 flex-1" />

          <div
            class="inline-flex shrink-0 overflow-hidden rounded border border-line/70 bg-graphite-deeper"
            role="group"
            :aria-label="t('gncLiveLab.displayMode')"
            data-testid="gnc-results-display-mode"
          >
            <button
              type="button"
              class="inline-flex items-center gap-1.5 px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
              :class="
                displayMode === 'charts'
                  ? 'bg-accent text-graphite-deeper'
                  : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
              "
              :aria-pressed="displayMode === 'charts'"
              data-testid="gnc-display-charts"
              @click="displayMode = 'charts'"
            >
              <LineChart :size="12" :stroke-width="1.7" />
              {{ t("gncLiveLab.displayCharts") }}
            </button>
            <button
              type="button"
              class="-ms-px inline-flex items-center gap-1.5 border-s border-line/70 px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
              :class="
                displayMode === 'data'
                  ? 'bg-accent text-graphite-deeper'
                  : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
              "
              :aria-pressed="displayMode === 'data'"
              data-testid="gnc-display-data"
              @click="displayMode = 'data'"
            >
              <Table2 :size="12" :stroke-width="1.7" />
              {{ t("gncLiveLab.displayData") }}
            </button>
            <button
              type="button"
              class="-ms-px inline-flex items-center gap-1.5 border-s border-line/70 px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
              :class="
                displayMode === 'explore'
                  ? 'bg-accent text-graphite-deeper'
                  : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
              "
              :aria-pressed="displayMode === 'explore'"
              data-testid="gnc-display-explore"
              @click="displayMode = 'explore'"
            >
              <ScatterChart :size="12" :stroke-width="1.7" />
              {{ t("gncLiveLab.displayExplore") }}
            </button>
          </div>
        </div>

        <section
          v-show="chartPageVisible('reference')"
          class="min-w-0 shrink-0 rounded border border-line/55 bg-graphite-deeper/30"
          data-layout-contract="persistent-reference-plots"
          data-testid="gnc-mission-reference-details"
          :data-state="missionTrackingState"
        >
          <header
            class="flex flex-wrap items-center gap-x-3 gap-y-1 px-2.5 py-1.5 text-2xs text-text-secondary"
          >
            <span class="font-medium text-text-primary">
              {{ t("gncLiveLab.missionReference.detailsTitle") }}
            </span>
            <span v-if="lab.missionReference" class="font-mono text-text-muted">
              {{ missionTrackingAvailableChannels.length }} /
              {{ MISSION_REFERENCE_TRACKING_CHANNELS.length }}
              {{ t("gncLiveLab.missionReference.channels") }}
            </span>
            <span v-else class="text-text-muted">
              {{
                t(`gncLiveLab.missionReference.state.${missionTrackingState}`)
              }}
            </span>
            <span
              v-if="lab.missionReference"
              class="ms-auto rounded border border-warning/40 bg-warning/[0.06] px-1.5 py-0.5 font-mono text-warning"
            >
              {{ t("gncLiveLab.missionReference.state.partial") }} ·
              {{ lab.missionReference.shortHash }}
            </span>
            <span
              v-if="runtimeGuidancePackage"
              class="rounded border border-accent/40 bg-accent/[0.06] px-1.5 py-0.5 font-mono text-accent"
              data-testid="gnc-runtime-reference-identity"
              :title="runtimeGuidancePackage.artifactSha256"
            >
              runtime {{ compactSha(runtimeGuidancePackage.artifactSha256) }}
              · solve
              {{ compactSha(runtimeGuidancePackage.missionSolveRequestSha256) }}
            </span>
          </header>
          <div
            class="grid gap-2 border-t border-line/45 p-2"
            :class="showPanelChrome ? 'xl:grid-cols-2' : 'grid-cols-1'"
          >
            <article
              class="min-w-0 rounded border border-line/45 bg-black/10 px-2 pt-1.5 xl:col-span-2"
              data-reference-chart="mission-reference-channel"
              :data-channel="activeMissionReferenceChannelId"
            >
              <div class="relative -mx-2 mb-1.5">
                <div
                  class="overflow-x-auto border-b border-line/45 px-2 pe-8"
                  role="tablist"
                  aria-label="Mission reference comparisons"
                  tabindex="0"
                  data-scroll-affordance="edge-fade"
                  data-testid="gnc-mission-reference-tabs"
                >
                  <div class="flex min-w-max items-end gap-3">
                    <div
                      v-for="group in missionReferenceTabGroups"
                      :key="group.id"
                      class="flex items-end gap-0.5"
                      :data-tab-group="group.id"
                    >
                      <span
                        class="mb-2 me-1 font-mono text-[8px] tracking-[0.16em] text-text-muted"
                      >
                        {{ group.label }}
                      </span>
                      <button
                        v-for="tab in missionReferenceTabsForGroup(group.id)"
                        :id="`gnc-mission-reference-tab-${tab.id}`"
                        :key="tab.id"
                        type="button"
                        role="tab"
                        :aria-selected="
                          activeMissionReferenceChannelId === tab.id
                        "
                        aria-controls="gnc-mission-reference-channel-panel"
                        :tabindex="
                          activeMissionReferenceChannelId === tab.id ? 0 : -1
                        "
                        :data-testid="`gnc-mission-reference-tab-${tab.id}`"
                        :data-channel="tab.id"
                        :class="[
                          'relative flex h-9 shrink-0 items-center gap-1.5 border-b-2 px-2 font-mono text-[10px] transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-accent',
                          activeMissionReferenceChannelId === tab.id
                            ? 'border-accent text-accent'
                            : 'border-transparent text-text-muted hover:border-line hover:text-text-secondary',
                        ]"
                        @click="selectMissionReferenceChannel(tab.id)"
                        @keydown="onMissionReferenceTabKeydown($event, tab.id)"
                      >
                        <span>{{ tab.label }}</span>
                        <span
                          class="text-[8px] uppercase tracking-wide"
                          :class="
                            tab.coverage === 'paired'
                              ? 'text-accent/80'
                              : 'text-warning'
                          "
                        >
                          {{ tab.coverage === "paired" ? "PAIR" : "REALIZED" }}
                        </span>
                      </button>
                    </div>
                  </div>
                </div>
                <span
                  class="pointer-events-none absolute inset-y-0 end-0 w-8 bg-gradient-to-l from-graphite-panel via-graphite-panel/85 to-transparent"
                  aria-hidden="true"
                  data-testid="gnc-mission-reference-tabs-affordance"
                />
              </div>
              <GncChartCardHeader
                chart-id="mission-reference-channel"
                :title="`${activeMissionReferenceTab.label} · ${activeMissionReferenceTab.unit}`"
                :focus-label="focusLabel()"
                @focus="openChartFocus('mission-reference-channel')"
              />
              <div
                id="gnc-mission-reference-channel-panel"
                class="relative min-h-[430px] w-full overflow-hidden"
                role="tabpanel"
                :aria-labelledby="`gnc-mission-reference-tab-${activeMissionReferenceChannelId}`"
                :data-channel="activeMissionReferenceChannelId"
                data-testid="gnc-mission-reference-channel-panel"
              >
                <div
                  ref="missionReferenceChannelEl"
                  class="absolute inset-0 overflow-hidden"
                  data-plotly-host="gnc-mission-reference-channel"
                />
                <div
                  v-if="!lab.missionReference"
                  class="pointer-events-none absolute inset-x-5 top-1/2 z-10 -translate-y-1/2 rounded border border-line/60 bg-graphite-deeper/90 px-3 py-2 text-center text-2xs shadow-lg shadow-black/30"
                  :class="{
                    'border-danger/50 text-danger':
                      missionTrackingState === 'error',
                    'border-accent/45 text-accent':
                      missionTrackingState === 'loading',
                    'text-text-secondary': missionTrackingState === 'no-active',
                  }"
                  :role="missionTrackingState === 'error' ? 'alert' : 'status'"
                  :data-state="missionTrackingState"
                  data-testid="gnc-mission-reference-plot-overlay"
                >
                  <Loader2
                    v-if="missionTrackingState === 'loading'"
                    :size="12"
                    class="me-1 inline animate-spin"
                    aria-hidden="true"
                  />
                  {{
                    t(
                      `gncLiveLab.missionReference.plotState.${missionTrackingState}`,
                    )
                  }}
                </div>
              </div>
            </article>
            <article
              class="min-w-0 rounded border border-line/45 bg-black/10 px-2 pt-1.5 xl:col-span-2"
              data-reference-chart="mission-runtime-lateral"
            >
              <GncChartCardHeader
                chart-id="mission-runtime-lateral"
                :title="t('gncLiveLab.missionReference.runtimeLateral')"
                :focus-label="focusLabel()"
                @focus="openChartFocus('mission-runtime-lateral')"
              />
              <div class="relative min-h-[430px] w-full overflow-hidden">
                <div
                  ref="missionRuntimeLateralEl"
                  class="absolute inset-0 overflow-hidden"
                  data-plotly-host="gnc-mission-runtime-lateral"
                />
                <div
                  v-if="!runtimeGuidancePackage"
                  class="pointer-events-none absolute inset-x-5 top-1/2 z-10 -translate-y-1/2 rounded border border-line/60 bg-graphite-deeper/90 px-3 py-2 text-center text-2xs text-text-secondary shadow-lg shadow-black/30"
                  role="status"
                >
                  {{ t("gncLiveLab.missionReference.runtimeTraceUnavailable") }}
                </div>
              </div>
            </article>
            <article
              class="min-w-0 rounded border border-line/45 bg-black/10 px-2 pt-1.5 xl:col-span-2"
              data-reference-chart="mission-runtime-control"
            >
              <GncChartCardHeader
                chart-id="mission-runtime-control"
                :title="t('gncLiveLab.missionReference.runtimeControl')"
                :focus-label="focusLabel()"
                @focus="openChartFocus('mission-runtime-control')"
              />
              <div class="relative min-h-[520px] w-full overflow-hidden">
                <div
                  ref="missionRuntimeControlEl"
                  class="absolute inset-0 overflow-hidden"
                  data-plotly-host="gnc-mission-runtime-control"
                />
                <div
                  v-if="!runtimeGuidancePackage"
                  class="pointer-events-none absolute inset-x-5 top-1/2 z-10 -translate-y-1/2 rounded border border-line/60 bg-graphite-deeper/90 px-3 py-2 text-center text-2xs text-text-secondary shadow-lg shadow-black/30"
                  role="status"
                >
                  {{ t("gncLiveLab.missionReference.runtimeTraceUnavailable") }}
                </div>
              </div>
            </article>
            <section
              class="rounded border border-line/40 bg-graphite-deeper/25 px-2 py-1.5 xl:col-span-2"
              data-testid="gnc-mission-reference-channel-registry"
            >
              <h4
                class="text-[10px] font-medium uppercase tracking-wide text-text-secondary"
              >
                {{ t("gncLiveLab.missionReference.channelRegistry") }}
              </h4>
              <ul
                class="mt-1 grid gap-1 text-[10px] sm:grid-cols-2 xl:grid-cols-4"
              >
                <li
                  v-for="channel in MISSION_REFERENCE_TRACKING_CHANNELS"
                  :key="channel.id"
                  class="flex min-w-0 items-center justify-between gap-2 rounded border border-line/35 px-1.5 py-1"
                  :data-channel="channel.id"
                >
                  <span class="truncate font-mono text-text-secondary">
                    {{ channel.legacyPair }}
                  </span>
                  <span
                    class="shrink-0 uppercase tracking-wide"
                    :class="
                      channel.availableFromMissionArtifact
                        ? 'text-accent'
                        : 'text-warning'
                    "
                  >
                    {{
                      t(
                        channel.availableFromMissionArtifact
                          ? "gncLiveLab.missionReference.artifactBacked"
                          : "gncLiveLab.missionReference.notGenerated",
                      )
                    }}
                  </span>
                </li>
              </ul>
            </section>
            <section
              v-if="lab.missionReference"
              class="xl:col-span-2 rounded border border-accent/25 bg-accent/[0.04] px-2 py-1.5"
              data-testid="gnc-mission-reference-realized-only"
            >
              <h4
                class="text-[10px] font-medium uppercase tracking-wide text-accent"
              >
                {{ t("gncLiveLab.missionReference.realizedOnlyTitle") }}
              </h4>
              <p class="mt-0.5 text-[10px] text-text-muted">
                {{ t("gncLiveLab.missionReference.realizedOnlyDetail") }}
              </p>
              <ul
                class="mt-1 grid gap-x-4 gap-y-1 text-[10px] text-text-muted md:grid-cols-2"
              >
                <li
                  v-for="channel in missionTrackingRealizedOnlyChannels"
                  :key="channel.id"
                  :data-channel="channel.id"
                >
                  <span class="font-mono text-text-secondary">{{
                    channel.legacyPair
                  }}</span>
                  — {{ channel.reasonWhenUnavailable }}
                </li>
              </ul>
            </section>
            <section
              v-if="lab.missionReference"
              class="xl:col-span-2 rounded border border-warning/25 bg-warning/[0.04] px-2 py-1.5"
              data-testid="gnc-mission-reference-channel-gaps"
            >
              <h4
                class="text-[10px] font-medium uppercase tracking-wide text-warning"
              >
                {{ t("gncLiveLab.missionReference.unavailableTitle") }}
              </h4>
              <ul
                class="mt-1 grid gap-x-4 gap-y-1 text-[10px] text-text-muted md:grid-cols-2"
              >
                <li
                  v-for="channel in missionTrackingUnavailableChannels"
                  :key="channel.id"
                  :data-channel="channel.id"
                >
                  <span class="font-mono text-text-secondary">{{
                    channel.legacyPair
                  }}</span>
                  — {{ channel.reasonWhenUnavailable }}
                </li>
              </ul>
            </section>
          </div>
        </section>

        <GncEngineeringEventStrip
          v-if="showPanelChrome && engineeringTelemetryAvailable"
          :events="engineeringEventResult.events"
          :omitted-transition-count="
            engineeringEventResult.omittedTransitionCount
          "
          :active-event-id="cursorHighlightedEventId"
          :emphasized-domains="emphasizedEventDomains"
          @select="selectEngineeringEvent"
        />

        <section
          v-if="showPanelChrome && engineeringTelemetryAvailable"
          class="rounded border border-line/45 bg-graphite-deeper/35"
          data-testid="gnc-interval-analysis"
        >
          <header
            class="flex flex-wrap items-center gap-2 border-b border-line/40 px-2.5 py-2"
          >
            <h4
              class="text-[11px] font-medium uppercase tracking-[0.12em] text-text-secondary"
            >
              {{ t("gncLiveLab.intervalAnalysis.title") }}
            </h4>
            <span class="font-mono text-[10px] text-text-muted">
              {{
                pendingRangeStartS === null
                  ? t("gncLiveLab.intervalAnalysis.idle")
                  : t("gncLiveLab.intervalAnalysis.pending", {
                      time: pendingRangeStartS.toFixed(3),
                    })
              }}
            </span>
            <button
              type="button"
              :class="[
                'ml-auto inline-flex h-7 items-center gap-1.5 rounded border px-2 text-[11px] transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
                rangeAnalysisArmed
                  ? 'border-accent/60 bg-accent/12 text-accent'
                  : 'border-line/65 text-text-secondary hover:border-accent/40 hover:text-accent',
              ]"
              data-testid="gnc-range-analysis-toggle"
              @click="toggleRangeAnalysis"
            >
              <Scan :size="13" :stroke-width="1.8" aria-hidden="true" />
              {{ t("gncLiveLab.intervalAnalysis.arm") }}
            </button>
            <button
              v-if="cursorPinned"
              type="button"
              class="inline-flex h-7 items-center rounded border border-line/65 px-2 text-[11px] text-text-secondary hover:border-accent/40 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
              data-testid="gnc-range-use-pinned"
              @click="usePinnedMomentForRangeEndpoint"
            >
              {{ t("gncLiveLab.intervalAnalysis.usePinned") }}
            </button>
            <button
              v-if="selectedRange || pendingRangeStartS !== null"
              type="button"
              class="inline-flex h-7 items-center rounded border border-line/65 px-2 text-[11px] text-text-secondary hover:border-accent/40 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
              data-testid="gnc-range-clear"
              @click="clearRangeAnalysis"
            >
              {{ t("gncLiveLab.intervalAnalysis.clear") }}
            </button>
          </header>

          <div
            v-if="intervalAnalysis?.kind === 'available'"
            class="divide-y divide-line/35"
            data-testid="gnc-interval-analysis-results"
          >
            <div
              class="flex flex-wrap items-center gap-x-4 gap-y-1 px-2.5 py-2 text-[10px] text-text-muted"
            >
              <span class="font-mono text-accent">
                {{ intervalAnalysis.currentCoverageStartS.toFixed(3) }} →
                {{ intervalAnalysis.currentCoverageEndS.toFixed(3) }} s
              </span>
              <span>
                {{
                  t("gncLiveLab.intervalAnalysis.duration", {
                    value: intervalAnalysis.durationS.toFixed(3),
                  })
                }}
              </span>
              <span>
                {{
                  t("gncLiveLab.intervalAnalysis.samples", {
                    current: intervalAnalysis.currentSampleCount,
                    reference: intervalAnalysis.referenceSampleCount,
                  })
                }}
              </span>
              <button
                type="button"
                class="ml-auto inline-flex h-6 items-center rounded border border-accent/45 px-1.5 text-[9px] text-accent hover:bg-accent/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                data-testid="gnc-range-pin-start"
                @click="pinRangeTime(intervalAnalysis.currentCoverageStartS)"
              >
                {{ t("gncLiveLab.intervalAnalysis.pinStart") }}
              </button>
            </div>
            <div class="grid gap-1.5 px-2.5 py-2 lg:grid-cols-2">
              <article
                v-for="metric in intervalAnalysis.metrics"
                :key="metric.key"
                class="rounded border border-line/35 bg-black/10 px-2 py-1.5"
                :data-interval-metric="metric.key"
              >
                <h5 class="text-[10px] font-medium text-text-secondary">
                  {{ t(`gncLiveLab.momentMetricLabel.${metric.key}`) }}
                </h5>
                <p class="mt-0.5 font-mono text-[9px] text-text-tertiary">
                  {{ metricStatText(metric.current) }}
                </p>
                <p class="mt-0.5 font-mono text-[9px] text-text-muted">
                  {{
                    metric.reference
                      ? metricStatText(metric.reference)
                      : t("gncLiveLab.intervalAnalysis.noReference")
                  }}
                </p>
              </article>
            </div>
            <div class="grid gap-1.5 px-2.5 py-2 sm:grid-cols-2">
              <article
                v-for="limit in intervalAnalysis.limits"
                :key="limit.key"
                class="rounded border border-line/35 bg-black/10 px-2 py-1.5"
                :data-interval-limit="limit.key"
              >
                <h5 class="text-[10px] font-medium text-text-secondary">
                  {{ t(`gncLiveLab.momentMetricLabel.${limit.key}`) }}
                </h5>
                <p class="mt-0.5 text-[9px] leading-tight text-text-tertiary">
                  {{ intervalLimitText(limit) }}
                </p>
                <button
                  v-if="limit.kind === 'configured' && limit.peakTimeS !== null"
                  type="button"
                  class="mt-1 inline-flex h-6 items-center rounded border border-accent/45 px-1.5 text-[9px] text-accent hover:bg-accent/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                  @click="showIntervalLimitEvidence(limit)"
                >
                  {{ t("gncLiveLab.intervalAnalysis.showPeak") }}
                </button>
              </article>
            </div>
            <div class="px-2.5 py-2 text-[9px] text-text-muted">
              <span
                v-for="transition in intervalAnalysis.transitions"
                :key="`${transition.timeS}-${transition.fromPhase}-${transition.toPhase}`"
                class="mr-2 inline-flex rounded border border-line/35 px-1.5 py-0.5 font-mono"
              >
                {{ transition.timeS.toFixed(3) }}s {{ transition.fromPhase }}→{{
                  transition.toPhase
                }}
              </span>
              <span v-if="intervalAnalysis.transitions.length === 0">
                {{ t("gncLiveLab.intervalAnalysis.noTransitions") }}
              </span>
            </div>
          </div>
          <p
            v-else-if="intervalAnalysis?.kind === 'unavailable'"
            class="px-2.5 py-2 text-[10px] text-text-muted"
            data-testid="gnc-interval-analysis-unavailable"
          >
            {{ t("gncLiveLab.intervalAnalysis.unavailable") }}
          </p>
        </section>

        <GncMomentInspector
          v-if="
            showPanelChrome &&
            momentInspectorSnapshot &&
            !focusedChartDefinition
          "
          :snapshot="momentInspectorSnapshot"
          :pinned="cursorPinned"
          :source-title="cursorSourceTitle"
          :explanation="momentExplanation"
          @release="linkedCursor.release"
          @show-evidence="showMomentEvidence"
        />

        <!-- ── J-GNC-LIVE-LAB.CHARTS — dedicated 3D + mini-chart pages ─── -->
        <!--
      Overview keeps six equally weighted operational signals: g-load,
      attitude, angular-rate response, fin activity, Mach/Q, and body loads.
      The 3D trajectory has its own full-rail inspection page so orbit/pan no
      longer consumes Overview's evidence matrix. Every chart preserves the
      same reference (compact dashed) + current (solid accent) overlay. Titles
      remain inline labels (Rule #88).
    -->
        <div
          v-if="!plotDataEmpty"
          v-show="!(isCanvasChrome && activeChartPage === 'reference')"
          :class="
            showPanelChrome
              ? 'mt-6 space-y-5'
              : activeChartPage === 'diag'
                ? CANVAS_DIAGNOSTIC_RAIL_CLASS
                : activeChartPage === 'overview'
                  ? CANVAS_OVERVIEW_RAIL_CLASS
                  : activeChartPage === 'trajectory'
                    ? CANVAS_OVERVIEW_RAIL_CLASS
                    : CANVAS_CHART_RAIL_CLASS
          "
          data-layout-contract="responsive-evidence-scroller"
          :data-chart-rail-layout="
            !showPanelChrome && activeChartPage === 'diag'
              ? 'diagnostic-evidence'
              : !showPanelChrome && activeChartPage === 'overview'
                ? 'overview-six-up'
                : !showPanelChrome && activeChartPage === 'trajectory'
                  ? 'trajectory-inspection'
                  : 'uniform-plots'
          "
          data-state="mini-charts"
        >
          <!-- 3D hero — full flight path in NEU coordinates ────────── -->
          <div
            v-show="chartPageVisible('trajectory')"
            :class="
              showPanelChrome ? 'space-y-1' : CANVAS_TRAJECTORY_CARD_CLASS
            "
            data-chart-card="trajectory-3d"
          >
            <GncChartCardHeader
              chart-id="trajectory-3d"
              :title="chartTitle('trajectory-3d')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('trajectory-3d')"
            />
            <div
              ref="trajEl3d"
              :class="
                showPanelChrome
                  ? 'min-h-[420px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-3d-trajectory"
            />
            <div
              :class="
                showPanelChrome
                  ? 'flex flex-wrap items-center gap-x-4 gap-y-1 text-3xs text-text-tertiary'
                  : 'hidden'
              "
            >
              <span class="flex items-center gap-1.5">
                <span class="inline-block h-px w-3 bg-accent" />{{
                  t("gncLiveLab.legendCurrent")
                }}
              </span>
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-px w-3"
                  style="
                    background: repeating-linear-gradient(
                      to right,
                      #8a929e 0 5px,
                      transparent 5px 8px
                    );
                  "
                  aria-hidden="true"
                />{{ referenceDisplayLabel }}
              </span>
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-1.5 w-1.5 rounded-full"
                  style="background: #22c55e"
                />{{ t("gncLiveLab.markerLaunch") }}
              </span>
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-1.5 w-1.5 rotate-45"
                  style="background: #d8a83a"
                />{{ t("gncLiveLab.markerApogee") }}
              </span>
            </div>
          </div>

          <!-- Acceleration g-load (signed vector magnitude) ────────── -->
          <div
            v-show="chartPageVisible('overview')"
            :class="[
              showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS,
              !showPanelChrome && isSelectedEvidence('accel')
                ? 'order-first lg:order-none'
                : '',
            ]"
            :data-selected-evidence="
              isSelectedEvidence('accel') ? 'true' : undefined
            "
          >
            <GncChartCardHeader
              chart-id="accel"
              :title="chartTitle('accel')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('accel')"
            />
            <div
              ref="accelEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-accel"
            />
          </div>

          <!-- Euler attitude (pitch/roll/yaw deg) ─────────────────── -->
          <div
            v-show="chartPageVisible('overview')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="attitude"
              :title="chartTitle('attitude')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('attitude')"
            />
            <div
              ref="attEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-attitude"
            />
            <div
              :class="
                showPanelChrome
                  ? 'flex flex-wrap items-center gap-x-4 gap-y-1 text-3xs text-text-tertiary'
                  : 'hidden'
              "
            >
              <span class="flex items-center gap-1.5">
                <span class="inline-block h-px w-3 bg-accent" />pitch
              </span>
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-px w-3"
                  style="background: #aaa48a"
                />roll
              </span>
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-px w-3"
                  style="background: #c4a3a3"
                />yaw
              </span>
              <span
                v-if="lab.missionReference"
                class="flex items-center gap-1.5 text-warning"
              >
                <span
                  class="inline-block h-px w-3"
                  style="background: #e5b94b"
                />{{ t("gncLiveLab.missionReference.pitchBearingCommands") }}
              </span>
            </div>
          </div>

          <div
            v-show="chartPagesVisible('overview', 'gnc')"
            :class="[
              showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS,
              !showPanelChrome && isSelectedEvidence('fins')
                ? 'order-first lg:order-none'
                : '',
            ]"
            :data-selected-evidence="
              isSelectedEvidence('fins') ? 'true' : undefined
            "
          >
            <GncChartCardHeader
              chart-id="omega"
              :title="chartTitle('omega')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('omega')"
            />
            <div
              ref="omegaEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-omega"
            />
            <div
              :class="
                showPanelChrome
                  ? 'flex flex-wrap items-center gap-x-4 gap-y-1 text-3xs text-text-tertiary'
                  : 'hidden'
              "
            >
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-px w-3"
                  style="background: #aaa48a"
                />roll
              </span>
              <span class="flex items-center gap-1.5">
                <span class="inline-block h-px w-3 bg-accent" />pitch
              </span>
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-px w-3"
                  style="background: #c4a3a3"
                />yaw
              </span>
            </div>
          </div>

          <div
            v-show="chartPagesVisible('overview', 'gnc')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="fins"
              :title="chartTitle('fins')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('fins')"
            >
              <template #meta>
                <span v-if="finCount > 0" class="ml-1 text-text-tertiary">
                  ({{ finCount }} fins)
                </span>
              </template>
            </GncChartCardHeader>
            <div
              ref="finEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-fins"
            />
            <p v-if="finCount === 0" class="text-3xs text-text-tertiary">
              {{ t("gncLiveLab.miniFinEmpty") }}
            </p>
          </div>

          <div
            v-show="chartPageVisible('gnc')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="guidance"
              :title="chartTitle('guidance')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('guidance')"
            >
              <template #meta>
                <label
                  v-if="availableGuidanceCommandDomains.length > 0"
                  class="ml-2 inline-flex items-center gap-1 text-3xs text-text-tertiary"
                >
                  <span>Command channel</span>
                  <select
                    v-model="selectedGuidanceCommandDomain"
                    data-testid="gnc-reference-command-domain"
                    class="max-w-44 rounded border border-line/60 bg-graphite-deeper px-1 py-0.5 font-mono text-3xs text-text-secondary"
                    aria-label="Command channel"
                  >
                    <option
                      v-for="domain in availableGuidanceCommandDomains"
                      :key="domain"
                      :value="domain"
                    >
                      {{ guidanceCommandDomainLabel(domain) }}
                    </option>
                  </select>
                </label>
              </template>
            </GncChartCardHeader>
            <div
              ref="guidanceEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-guidance"
            />
          </div>

          <div
            v-show="chartPageVisible('gnc')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="control"
              :title="chartTitle('control')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('control')"
            />
            <div
              ref="controlEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-control"
            />
          </div>

          <div
            v-show="chartPageVisible('gnc')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="actuator-trace"
              :title="chartTitle('actuator-trace')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('actuator-trace')"
            >
              <template #meta>
                <span v-if="traceFinCount > 0" class="ml-1 text-text-tertiary">
                  ({{ traceFinCount }} fins)
                </span>
              </template>
            </GncChartCardHeader>
            <div
              ref="actuatorTraceEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-actuator-trace"
            />
          </div>

          <GncNavigationDiagnostics
            v-show="chartPageVisible('diag')"
            :class="
              showPanelChrome
                ? 'min-h-[25rem]'
                : 'h-full w-[calc(100%-0.5rem)] min-w-[11.25rem] shrink-0 snap-start lg:col-span-2 lg:h-auto lg:w-auto lg:min-w-0 lg:shrink'
            "
            :current-trace="currentNavigationTrace"
            :reference-trace="referenceNavigationTrace"
            :reference-label="referenceDisplayLabel"
            :has-reference-run="lab.referenceTrajectory !== null"
            :selected-time-s="linkedCursor.cursorTimeS.value"
            @preview="linkedCursor.preview($event, 'nav-health')"
            @clear-preview="linkedCursor.clearPreview()"
            @pin="linkedCursor.pin($event, 'nav-health')"
          />

          <div
            v-show="chartPageVisible('diag')"
            :class="[
              showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS,
              showPanelChrome ? '' : 'lg:col-span-3 lg:min-h-[30rem]',
            ]"
            data-chart-card="navigation-health-evidence"
            :data-layout-contract="
              showPanelChrome ? undefined : 'evidence-plus-minimum-plot'
            "
          >
            <GncChartCardHeader
              chart-id="nav-health"
              :title="chartTitle('nav-health')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('nav-health')"
            />
            <GncNavigationValidityEvidence :node="navigationValidityEvidence" />
            <div
              ref="navHealthEl"
              :class="
                showPanelChrome
                  ? 'min-h-[180px] w-full'
                  : 'min-h-[12rem] flex-1 w-full overflow-hidden'
              "
              :data-canvas-min-height="
                showPanelChrome ? undefined : 'navigation-health-plot'
              "
              data-plotly-host="gnc-live-nav-health"
            />
          </div>

          <div
            v-show="chartPageVisible('diag')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="controller-diag"
              :title="chartTitle('controller-diag')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('controller-diag')"
            />
            <div
              ref="controllerDiagEl"
              :class="
                showPanelChrome
                  ? 'min-h-[180px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-controller-diag"
            />
          </div>

          <!-- J-MARGINS-MIGRATE (B.1b) — GM/PM over flight time. Only
           shown when the shared margins sweep has a result (the Stage 3
           margins card drives the POST; this band re-reads it). -->
          <div
            v-show="chartPageVisible('diag') && marginsAvailable"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="margins"
              :title="chartTitle('margins')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('margins')"
            />
            <div
              ref="marginsEl"
              :class="
                showPanelChrome
                  ? 'min-h-[180px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-margins"
            />
          </div>

          <div
            v-show="chartPagesVisible('overview', 'aero')"
            :class="[
              showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS,
              !showPanelChrome && isSelectedEvidence('environment')
                ? 'order-first lg:order-none'
                : '',
            ]"
            :data-selected-evidence="
              isSelectedEvidence('environment') ? 'true' : undefined
            "
          >
            <GncChartCardHeader
              chart-id="environment"
              :title="chartTitle('environment')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('environment')"
            />
            <div
              ref="envEl"
              :class="
                showPanelChrome
                  ? 'min-h-[180px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-env"
            />
            <div
              :class="
                showPanelChrome
                  ? 'flex flex-wrap items-center gap-x-4 gap-y-1 text-3xs text-text-tertiary'
                  : 'hidden'
              "
            >
              <span class="flex items-center gap-1.5">
                <span class="inline-block h-px w-3 bg-accent" />Mach (left)
              </span>
              <span class="flex items-center gap-1.5">
                <span
                  class="inline-block h-px w-3"
                  style="background: #d8a83a"
                />Q kPa (right)
              </span>
            </div>
          </div>

          <div
            v-show="chartPageVisible('aero')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="aero-coeff"
              :title="chartTitle('aero-coeff')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('aero-coeff')"
            />
            <div
              ref="aeroCoeffEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-aero-coeff"
            />
          </div>

          <div
            v-show="chartPagesVisible('overview', 'aero')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="body-loads"
              :title="chartTitle('body-loads')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('body-loads')"
            />
            <div
              ref="bodyLoadsEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-body-loads"
            />
          </div>

          <!-- ── J-GNC-SURFACE Work A — terminal-guidance page ─────────── -->
          <!-- LOS rate (core PN observable) + APN/PN badge (Rule #56). -->
          <div
            v-show="chartPageVisible('terminal')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="los-rate"
              :title="chartTitle('los-rate')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('los-rate')"
            >
              <template #meta>
                <span
                  class="ml-2 rounded border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-[9px] normal-case tracking-normal text-accent"
                  data-testid="gnc-terminal-pn-badge"
                >
                  {{
                    currentIsAugmentedPn
                      ? t("gncLiveLab.badgeApn")
                      : t("gncLiveLab.badgePn")
                  }}
                </span>
              </template>
            </GncChartCardHeader>
            <div
              ref="losRateEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-los-rate"
            />
          </div>

          <div
            v-show="chartPageVisible('terminal')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="zem"
              :title="chartTitle('zem')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('zem')"
            />
            <div
              ref="zemEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-zem"
            />
          </div>

          <div
            v-show="chartPageVisible('terminal')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="tgo"
              :title="chartTitle('tgo')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('tgo')"
            />
            <div
              ref="tgoEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-tgo"
            />
          </div>

          <div
            v-show="chartPageVisible('terminal')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="closing"
              :title="chartTitle('closing')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('closing')"
            />
            <div
              ref="closingEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-closing"
            />
          </div>

          <div
            v-show="chartPageVisible('terminal')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="min-range"
              :title="chartTitle('min-range')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('min-range')"
            />
            <div
              ref="minRangeEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-min-range"
            />
          </div>

          <div
            v-show="chartPageVisible('terminal')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="los-rejections"
              :title="chartTitle('los-rejections')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('los-rejections')"
            />
            <div
              ref="losRejEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-los-rej"
            />
          </div>

          <div
            v-show="chartPageVisible('terminal')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="program-timeline"
              :title="chartTitle('program-timeline')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('program-timeline')"
            />
            <div
              ref="programTimelineEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-program-timeline"
            />
          </div>

          <!-- ── J-GNC-SURFACE Work C — sensor measured-vs-truth page ───── -->
          <div
            v-show="chartPageVisible('sensor')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="seeker-los"
              :title="chartTitle('seeker-los')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('seeker-los')"
            />
            <div
              ref="seekerLosEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-seeker-los"
            />
          </div>

          <div
            v-show="chartPageVisible('sensor')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="target-accel"
              :title="chartTitle('target-accel')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('target-accel')"
            />
            <div
              ref="targetAccelEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-target-accel"
            />
          </div>

          <div
            v-show="chartPageVisible('sensor')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="sensor-actuator"
              :title="chartTitle('sensor-actuator')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('sensor-actuator')"
            />
            <div
              ref="sensorActuatorEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-sensor-actuator"
            />
          </div>

          <div
            v-show="chartPageVisible('sensor')"
            :class="showPanelChrome ? 'space-y-1' : CANVAS_EVIDENCE_CARD_CLASS"
          >
            <GncChartCardHeader
              chart-id="seeker-gate"
              :title="chartTitle('seeker-gate')"
              :focus-label="focusLabel()"
              @focus="openChartFocus('seeker-gate')"
            />
            <div
              ref="seekerGateEl"
              :class="
                showPanelChrome
                  ? 'min-h-[160px] w-full'
                  : 'min-h-0 flex-1 w-full overflow-hidden'
              "
              data-plotly-host="gnc-live-seeker-gate"
            />
          </div>
        </div>

        <!-- ── Rule #17 — 8 canonical acceptance metrics ──────────────── -->
        <!--
          Acceptance is supporting chart evidence. Keeping it inside the
          chart workspace's existing scroll owner preserves the primary plot
          viewport while leaving every metric and provenance row reachable.
          In full chrome the `contents` workspace retains document flow.
        -->
        <div
          :class="
            showPanelChrome ? 'mt-6 space-y-2' : 'shrink-0 space-y-1 pb-2'
          "
          data-section="acceptance"
          data-rule17-surface="gnc-live-acceptance"
        >
          <header class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h4
              class="text-3xs font-medium uppercase tracking-wide text-text-secondary"
            >
              {{ t("gncLiveLab.acceptTitle") }}
            </h4>
            <span
              v-if="acceptanceMetricsVisible && acceptanceTally.graded > 0"
              class="text-3xs text-text-tertiary"
              data-stat="acceptance-tally"
              >{{ acceptanceTally.pass }}/{{
                acceptanceTally.graded
              }}
              pass</span
            >
            <span
              v-else-if="!acceptanceAvailable"
              class="text-3xs text-text-tertiary"
              data-stat="acceptance-empty"
              >{{ t("gncLiveLab.acceptEmpty") }}</span
            >
            <span
              v-else
              class="text-3xs text-warning"
              data-stat="acceptance-mode-unavailable"
              >{{ t("gncLiveLab.acceptScheduleUnavailable") }}</span
            >
          </header>
          <div
            class="rounded-md border border-line/70 bg-graphite-deeper/45 px-2 py-1.5 text-3xs text-text-muted"
            data-stat="acceptance-provenance"
          >
            <div>
              {{ t("gncLiveLab.acceptSourceLabel") }}:
              <span class="text-text-secondary">{{
                t("gncLiveLab.acceptSourceControllerClass")
              }}</span>
            </div>
            <div>
              {{ t("gncLiveLab.acceptEffectiveSourceLabel") }}:
              <span class="text-text-secondary">{{
                effectiveGainSourceText
              }}</span>
            </div>
            <div>{{ t("gncLiveLab.acceptNotCurrentGains") }}</div>
          </div>
          <p
            v-if="acceptanceContext"
            :class="[
              showPanelChrome ? 'text-2xs' : 'truncate text-[10px]',
              {
                'text-text-muted': acceptanceContext.state === 'neutral',
                'text-warning': acceptanceContext.state === 'warn',
                'text-danger': acceptanceContext.state === 'danger',
              },
            ]"
            data-stat="acceptance-context"
          >
            {{ acceptanceContext.text }}
          </p>
          <ul
            v-if="acceptanceMetricsVisible"
            :class="
              showPanelChrome
                ? 'grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-4'
                : 'grid grid-cols-4 gap-1'
            "
            data-grid="acceptance-metrics"
          >
            <li
              v-for="row in acceptanceRows"
              :key="row.key"
              :class="[
                showPanelChrome ? 'px-2 py-1.5' : 'px-1.5 py-1',
                'rounded-md border text-3xs',
                {
                  'border-line bg-graphite-deeper/40 text-text-secondary':
                    row.state === 'unscored',
                  'border-success/40 bg-success/5 text-success':
                    row.state === 'pass',
                  'border-danger/40 bg-danger/5 text-danger':
                    row.state === 'fail',
                },
              ]"
              :data-metric="row.key"
              :data-state="row.state"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-text-tertiary">{{ row.label }}</span>
                <span
                  v-if="row.state === 'pass'"
                  class="font-mono text-success"
                  aria-label="pass"
                  >✓</span
                >
                <span
                  v-else-if="row.state === 'fail'"
                  class="font-mono text-danger"
                  aria-label="fail"
                  >✗</span
                >
                <span
                  v-else
                  class="font-mono text-text-tertiary"
                  aria-label="unscored"
                  >—</span
                >
              </div>
              <div class="mt-0.5 flex items-baseline justify-between gap-2">
                <span class="font-display tabular-nums">{{ row.text }}</span>
                <span class="text-text-muted">{{ row.passText }}</span>
              </div>
            </li>
          </ul>
        </div>
      </div>

      <aside
        v-if="canvasAnalysisDockVisible"
        ref="analysisDrawerEl"
        :class="[
          'flex min-h-0 min-w-0 flex-col overflow-hidden border border-line/55 bg-graphite-deeper/95',
          !analysisDrawerDesktop
            ? mobileAnalysisExpanded
              ? 'relative max-h-[11rem]'
              : 'relative max-h-11'
            : analysisDrawerPinned
              ? 'relative h-full max-h-none'
              : analysisDrawerOpen
                ? 'absolute inset-y-0 z-30 h-full max-h-none shadow-[-18px_0_48px_rgba(0,0,0,0.48)] rtl:shadow-[18px_0_48px_rgba(0,0,0,0.48)]'
                : 'hidden',
        ]"
        :style="analysisDrawerStyle"
        :aria-label="t('gncLiveLab.engineeringEvents.title')"
        :data-layout-contract="analysisDrawerLayoutMode"
        :data-drawer-pinned="analysisDrawerPinned ? 'true' : 'false'"
        data-testid="gnc-analysis-dock"
      >
        <div
          v-if="analysisDrawerDesktop && analysisDrawerOpen"
          class="analysis-drawer-resize-handle absolute inset-y-0 z-20 w-3 cursor-col-resize touch-none focus:outline-none focus-visible:bg-accent/10"
          role="separator"
          tabindex="0"
          aria-orientation="vertical"
          :aria-label="t('gncLiveLab.analysisDrawerResize')"
          :title="t('gncLiveLab.analysisDrawerResize')"
          :aria-valuemin="ANALYSIS_DRAWER_MIN_WIDTH_PX"
          :aria-valuemax="analysisDrawerMaxWidthPx"
          :aria-valuenow="analysisDrawerWidthPx"
          data-testid="gnc-analysis-drawer-resize"
          @keydown="onAnalysisResizeKeydown"
          @pointerdown="onAnalysisResizePointerDown"
          @pointermove="onAnalysisResizePointerMove"
          @pointerup="onAnalysisResizePointerEnd"
          @pointercancel="onAnalysisResizePointerEnd"
        >
          <span
            class="absolute inset-y-0 start-1/2 w-px bg-line/70 transition-colors"
            aria-hidden="true"
          />
        </div>

        <header
          v-if="analysisDrawerDesktop"
          class="flex min-h-12 shrink-0 items-center gap-2 border-b border-line/55 bg-black/20 px-3"
          data-testid="gnc-analysis-drawer-header"
        >
          <div class="min-w-0 flex-1">
            <h4
              class="truncate font-sans text-sm font-medium text-text-primary"
              data-testid="gnc-analysis-dock-title"
            >
              {{ t("gncLiveLab.analysisDockTitle") }}
            </h4>
            <p
              class="truncate text-xs text-text-muted"
              :class="{
                'text-danger': analysisDrawerFindingTone === 'danger',
                'text-warning': analysisDrawerFindingTone === 'warning',
              }"
              data-testid="gnc-analysis-dock-causal-summary"
            >
              {{ causalDiagnosisDrawerSummary }}
            </p>
          </div>
          <button
            v-if="analysisDrawerCanPin"
            type="button"
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded border border-line/60 text-text-secondary transition-colors hover:border-accent/45 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :class="
              analysisDrawerPinned
                ? 'border-accent/55 bg-accent/[0.08] text-accent'
                : ''
            "
            :aria-label="
              t(
                analysisDrawerPinned
                  ? 'gncLiveLab.analysisDrawerUnpin'
                  : 'gncLiveLab.analysisDrawerPin',
              )
            "
            :title="
              t(
                analysisDrawerPinned
                  ? 'gncLiveLab.analysisDrawerUnpin'
                  : 'gncLiveLab.analysisDrawerPin',
              )
            "
            :aria-pressed="analysisDrawerPinned"
            data-testid="gnc-analysis-drawer-pin"
            @click="toggleAnalysisDrawerPin"
          >
            <PinOff
              v-if="analysisDrawerPinned"
              :size="14"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            <Pin v-else :size="14" :stroke-width="1.8" aria-hidden="true" />
          </button>
          <button
            type="button"
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded border border-line/60 text-text-secondary transition-colors hover:border-accent/45 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :aria-label="t('gncLiveLab.analysisDrawerClose')"
            :title="t('gncLiveLab.analysisDrawerClose')"
            data-testid="gnc-analysis-drawer-close"
            @click="closeAnalysisDrawer()"
          >
            <X :size="14" :stroke-width="1.8" aria-hidden="true" />
          </button>
        </header>

        <button
          v-else
          type="button"
          class="grid h-11 shrink-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-2 border-b border-line/45 px-2 text-xs leading-4 text-text-secondary transition-colors hover:border-accent/40 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-accent"
          :aria-expanded="mobileAnalysisExpanded"
          aria-controls="gnc-analysis-dock-content"
          data-testid="gnc-analysis-dock-toggle"
          @click="mobileAnalysisExpanded = !mobileAnalysisExpanded"
        >
          <span class="min-w-0 text-start">
            <span
              class="block text-xs font-medium"
              :class="
                locale === 'en'
                  ? 'uppercase tracking-[0.12em]'
                  : 'normal-case tracking-normal'
              "
              data-testid="gnc-analysis-dock-title"
            >
              {{ t("gncLiveLab.analysisDockTitle") }}
            </span>
            <span
              v-if="lab.currentTrajectory?.meta?.subsystemHealth"
              class="block truncate text-xs normal-case tracking-normal text-text-muted"
              data-testid="gnc-analysis-dock-causal-summary"
            >
              {{ causalDiagnosisDrawerSummary }}
            </span>
          </span>
          <span
            class="font-mono text-xs text-accent"
            data-testid="gnc-analysis-dock-action"
          >
            {{
              t(
                mobileAnalysisExpanded
                  ? "gncLiveLab.analysisDockHide"
                  : "gncLiveLab.analysisDockShow",
              )
            }}
          </span>
        </button>

        <div
          v-if="momentInspectorSnapshot && !focusedChartDefinition"
          class="z-10 shrink-0 items-center gap-2 border-b border-accent/30 bg-graphite-deeper px-2 py-1.5"
          :class="
            analysisDrawerDesktop || mobileAnalysisExpanded ? 'flex' : 'hidden'
          "
          aria-live="polite"
          data-testid="gnc-dock-pinned-summary"
        >
          <button
            type="button"
            class="flex min-w-0 flex-1 items-center gap-2 text-left focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            aria-controls="gnc-dock-inspector-details"
            data-testid="gnc-dock-inspector-jump"
            @click="revealDockInspector"
          >
            <span
              class="shrink-0 text-xs font-medium text-text-secondary"
              :class="
                locale === 'en'
                  ? 'uppercase tracking-[0.12em]'
                  : 'normal-case tracking-normal'
              "
            >
              {{ t("gncLiveLab.momentInspectorTitle") }}
            </span>
            <span class="shrink-0 font-mono text-xs tabular-nums text-accent">
              {{ momentInspectorSnapshot.selectedTimeS.toFixed(3) }} s
            </span>
            <span class="truncate text-xs text-text-muted">
              {{ cursorSourceTitle }}
            </span>
          </button>
          <button
            type="button"
            class="inline-flex h-7 shrink-0 items-center rounded border border-accent/45 px-1.5 text-xs text-accent transition-colors hover:bg-accent/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            data-testid="gnc-dock-moment-release"
            @click="linkedCursor.release"
          >
            {{ t("gncLiveLab.momentRelease") }}
          </button>
        </div>

        <div
          id="gnc-analysis-dock-content"
          ref="analysisDockScrollEl"
          class="min-h-0 flex-1 overflow-x-hidden overflow-y-auto"
          :class="
            analysisDrawerDesktop || mobileAnalysisExpanded ? 'block' : 'hidden'
          "
          data-testid="gnc-analysis-dock-scroll"
        >
          <GncSubsystemHealthChain
            v-if="lab.currentTrajectory?.meta?.subsystemHealth"
            :report="lab.currentTrajectory.meta.subsystemHealth"
            :cursor-time-s="linkedCursor.cursorTimeS.value"
            compact
            :class="
              props.activeWorkMode === 'diagnose'
                ? 'ring-1 ring-inset ring-accent/30'
                : ''
            "
            @show-evidence="showSubsystemEvidence"
            @pin-time="pinDiagnosisOnset"
          />

          <section
            class="border-b border-line/45 bg-black/10"
            data-testid="gnc-interval-analysis-dock"
          >
            <header class="flex flex-wrap items-center gap-1.5 px-2 py-1.5">
              <h4
                class="text-xs font-medium text-text-secondary"
                :class="
                  locale === 'en'
                    ? 'uppercase tracking-[0.12em]'
                    : 'normal-case tracking-normal'
                "
              >
                {{ t("gncLiveLab.intervalAnalysis.title") }}
              </h4>
              <button
                type="button"
                :class="[
                  'ms-auto inline-flex h-7 items-center gap-1 rounded border px-1.5 text-xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
                  rangeAnalysisArmed
                    ? 'border-accent/60 bg-accent/12 text-accent'
                    : 'border-line/65 text-text-secondary hover:border-accent/40 hover:text-accent',
                ]"
                data-testid="gnc-range-analysis-toggle-dock"
                @click="toggleRangeAnalysis"
              >
                <Scan :size="11" :stroke-width="1.8" aria-hidden="true" />
                {{ t("gncLiveLab.intervalAnalysis.arm") }}
              </button>
              <button
                v-if="cursorPinned"
                type="button"
                class="inline-flex h-7 items-center rounded border border-line/65 px-1.5 text-xs text-text-secondary hover:border-accent/40 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                data-testid="gnc-range-use-pinned-dock"
                @click="usePinnedMomentForRangeEndpoint"
              >
                {{ t("gncLiveLab.intervalAnalysis.usePinnedShort") }}
              </button>
              <button
                v-if="selectedRange || pendingRangeStartS !== null"
                type="button"
                class="inline-flex h-7 items-center rounded border border-line/65 px-1.5 text-xs text-text-secondary hover:border-accent/40 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                data-testid="gnc-range-clear-dock"
                @click="clearRangeAnalysis"
              >
                {{ t("gncLiveLab.intervalAnalysis.clear") }}
              </button>
              <p class="w-full font-mono text-xs text-text-muted">
                {{
                  pendingRangeStartS === null
                    ? t("gncLiveLab.intervalAnalysis.idle")
                    : t("gncLiveLab.intervalAnalysis.pending", {
                        time: pendingRangeStartS.toFixed(3),
                      })
                }}
              </p>
            </header>

            <div
              v-if="intervalAnalysis?.kind === 'available'"
              class="space-y-1.5 px-2 pb-2 text-xs"
              data-testid="gnc-interval-analysis-results-dock"
            >
              <div
                class="grid grid-cols-4 gap-1"
                role="tablist"
                :aria-label="t('gncLiveLab.intervalAnalysis.dockTabs')"
                data-testid="gnc-interval-dock-tabs"
              >
                <button
                  v-for="tab in [
                    'summary',
                    'metrics',
                    'limits',
                    'phases',
                  ] as const"
                  :key="tab"
                  type="button"
                  role="tab"
                  :aria-selected="activeIntervalDockTab === tab"
                  :class="[
                    'h-7 rounded border px-1 text-xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
                    activeIntervalDockTab === tab
                      ? 'border-accent/60 bg-accent/12 text-accent'
                      : 'border-line/45 text-text-muted hover:border-accent/40 hover:text-text-secondary',
                  ]"
                  :data-testid="`gnc-interval-dock-tab-${tab}`"
                  @click="selectIntervalDockTab(tab)"
                >
                  {{ t(`gncLiveLab.intervalAnalysis.tab.${tab}`) }}
                </button>
              </div>

              <div
                v-if="activeIntervalDockTab === 'summary'"
                class="space-y-1.5"
                role="tabpanel"
                data-testid="gnc-interval-dock-panel-summary"
              >
                <div class="font-mono text-accent">
                  {{ intervalAnalysis.currentCoverageStartS.toFixed(3) }} →
                  {{ intervalAnalysis.currentCoverageEndS.toFixed(3) }} s
                </div>
                <div class="grid grid-cols-2 gap-1">
                  <div class="rounded border border-line/35 px-1.5 py-1">
                    <span class="text-text-muted">
                      {{ t("gncLiveLab.intervalAnalysis.durationLabel") }}
                    </span>
                    <p class="font-mono text-text-secondary">
                      {{ intervalAnalysis.durationS.toFixed(3) }} s
                    </p>
                  </div>
                  <div class="rounded border border-line/35 px-1.5 py-1">
                    <span class="text-text-muted">
                      {{ t("gncLiveLab.intervalAnalysis.sampleCountLabel") }}
                    </span>
                    <p class="font-mono text-text-secondary">
                      {{ intervalAnalysis.currentSampleCount }} /
                      {{ intervalAnalysis.referenceSampleCount }}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  class="inline-flex h-7 items-center rounded border border-accent/45 px-1.5 text-xs text-accent hover:bg-accent/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                  data-testid="gnc-range-pin-start-dock"
                  @click="pinRangeTime(intervalAnalysis.currentCoverageStartS)"
                >
                  {{ t("gncLiveLab.intervalAnalysis.pinStart") }}
                </button>
              </div>

              <div
                v-else-if="activeIntervalDockTab === 'metrics'"
                class="space-y-1.5"
                role="tabpanel"
                data-testid="gnc-interval-dock-panel-metrics"
              >
                <article
                  v-for="metric in intervalAnalysis.metrics"
                  :key="metric.key"
                  class="rounded border border-line/35 px-1.5 py-1"
                  :data-interval-metric-dock="metric.key"
                >
                  <span class="text-text-secondary">
                    {{ t(`gncLiveLab.momentMetricLabel.${metric.key}`) }}
                  </span>
                  <p class="font-mono text-text-tertiary">
                    {{ metricStatText(metric.current) }}
                  </p>
                  <p class="font-mono text-text-muted">
                    {{
                      metric.reference
                        ? metricStatText(metric.reference)
                        : t("gncLiveLab.intervalAnalysis.noReference")
                    }}
                  </p>
                </article>
              </div>

              <div
                v-else-if="activeIntervalDockTab === 'limits'"
                class="space-y-1.5"
                role="tabpanel"
                data-testid="gnc-interval-dock-panel-limits"
              >
                <article
                  v-for="limit in intervalAnalysis.limits"
                  :key="limit.key"
                  class="rounded border border-line/35 px-1.5 py-1"
                  :data-interval-limit-dock="limit.key"
                >
                  <span class="text-text-secondary">
                    {{ t(`gncLiveLab.momentMetricLabel.${limit.key}`) }}
                  </span>
                  <p class="text-text-tertiary">
                    {{ intervalLimitText(limit) }}
                  </p>
                  <button
                    v-if="
                      limit.kind === 'configured' && limit.peakTimeS !== null
                    "
                    type="button"
                    class="mt-1 inline-flex h-7 items-center rounded border border-accent/45 px-1.5 text-xs text-accent hover:bg-accent/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                    @click="showIntervalLimitEvidence(limit)"
                  >
                    {{ t("gncLiveLab.intervalAnalysis.showPeak") }}
                  </button>
                </article>
              </div>

              <div
                v-else
                class="space-y-1.5"
                role="tabpanel"
                data-testid="gnc-interval-dock-panel-phases"
              >
                <span
                  v-for="transition in intervalAnalysis.transitions"
                  :key="`${transition.timeS}-${transition.fromPhase}-${transition.toPhase}`"
                  class="inline-flex rounded border border-line/35 px-1.5 py-0.5 font-mono text-text-tertiary"
                  data-interval-transition-dock
                >
                  {{ transition.timeS.toFixed(3) }}s
                  {{ transition.fromPhase }}→{{ transition.toPhase }}
                </span>
                <p
                  v-if="intervalAnalysis.transitions.length === 0"
                  class="text-text-muted"
                >
                  {{ t("gncLiveLab.intervalAnalysis.noTransitions") }}
                </p>
                <p
                  v-if="intervalAnalysis.omittedTransitionCount > 0"
                  class="text-text-muted"
                  data-testid="gnc-interval-dock-omitted-transitions"
                >
                  {{
                    t("gncLiveLab.intervalAnalysis.omittedTransitions", {
                      count: intervalAnalysis.omittedTransitionCount,
                    })
                  }}
                </p>
              </div>
            </div>
          </section>

          <GncEngineeringEventStrip
            v-if="engineeringTelemetryAvailable"
            :events="engineeringEventResult.events"
            :omitted-transition-count="
              engineeringEventResult.omittedTransitionCount
            "
            :active-event-id="cursorHighlightedEventId"
            :emphasized-domains="emphasizedEventDomains"
            @select="selectEngineeringEvent"
          />

          <div
            v-if="momentInspectorSnapshot && !focusedChartDefinition"
            id="gnc-dock-inspector-details"
          >
            <GncMomentInspector
              :snapshot="momentInspectorSnapshot"
              :pinned="cursorPinned"
              :source-title="cursorSourceTitle"
              :explanation="momentExplanation"
              explanation-layout="compact"
              compact-header
              @release="linkedCursor.release"
              @show-evidence="showMomentEvidence"
            />
          </div>
        </div>
      </aside>
    </div>

    <!--
      Alert evidence belongs to the panel, not to a chart grid. Keeping this
      inspector as an absolute child of `panelRootEl` makes it available from
      Charts, Data and Explore while preserving every workspace dimension.
      The operational rail above is the always-visible summary; this is the
      explicit, scrollable disclosure for the complete hierarchy.
    -->
    <aside
      v-if="isCanvasChrome && lab.currentTrajectory && alertsInspectorOpen"
      id="gnc-alerts-inspector"
      ref="alertsInspectorEl"
      :class="[
        'z-40 flex min-h-0 min-w-0 flex-col overflow-hidden border border-line/60 bg-graphite-deeper/95',
        alertsInspectorDesktop
          ? 'absolute inset-y-0 max-h-none shadow-[-18px_0_48px_rgba(0,0,0,0.48)] rtl:shadow-[18px_0_48px_rgba(0,0,0,0.48)]'
          : 'absolute inset-x-0 bottom-0 max-h-[min(65dvh,32rem)] shadow-[0_-18px_48px_rgba(0,0,0,0.58)]',
      ]"
      :style="alertsInspectorStyle"
      role="dialog"
      :aria-label="t('gncLiveLab.alertHierarchy.inspectorTitle')"
      :data-layout-contract="alertsInspectorLayoutMode"
      :data-alert-count="operatorAlerts.length"
      data-testid="gnc-alerts-inspector"
    >
      <div
        v-if="alertsInspectorDesktop"
        class="alerts-inspector-resize-handle absolute inset-y-0 z-20 w-3 cursor-col-resize touch-none focus:outline-none focus-visible:bg-accent/10"
        role="separator"
        tabindex="0"
        aria-orientation="vertical"
        :aria-label="t('gncLiveLab.alertHierarchy.resizeInspector')"
        :title="t('gncLiveLab.alertHierarchy.resizeInspector')"
        :aria-valuemin="ALERTS_INSPECTOR_MIN_WIDTH_PX"
        :aria-valuemax="alertsInspectorMaxWidthPx"
        :aria-valuenow="alertsInspectorWidthPx"
        data-testid="gnc-alerts-inspector-resize"
        @keydown="onAlertsResizeKeydown"
        @pointerdown="onAlertsResizePointerDown"
        @pointermove="onAlertsResizePointerMove"
        @pointerup="onAlertsResizePointerEnd"
        @pointercancel="onAlertsResizePointerEnd"
      >
        <span
          class="absolute inset-y-0 start-1/2 w-px bg-line/70 transition-colors"
          aria-hidden="true"
        />
      </div>

      <header
        class="flex min-h-11 shrink-0 items-center gap-2 border-b border-line/55 bg-black/20 px-3 sm:min-h-12"
        data-testid="gnc-alerts-inspector-header"
      >
        <AlertTriangle
          v-if="highestOperatorAlert"
          :size="15"
          :stroke-width="1.8"
          class="shrink-0"
          :class="{
            'text-danger': highestAlertSeverity === 'failure',
            'text-orange-300': highestAlertSeverity === 'violation',
            'text-amber-300': highestAlertSeverity === 'warning',
            'text-accent': highestAlertSeverity === 'advisory',
            'text-text-muted': highestAlertSeverity === 'info',
          }"
          aria-hidden="true"
        />
        <Bell
          v-else
          :size="15"
          :stroke-width="1.8"
          class="shrink-0 text-text-muted"
          aria-hidden="true"
        />
        <div class="min-w-0 flex-1">
          <h4
            class="truncate text-sm font-medium text-text-primary"
            data-testid="gnc-alerts-inspector-title"
          >
            {{ t("gncLiveLab.alertHierarchy.inspectorTitle") }}
          </h4>
          <p
            class="truncate text-xs text-text-muted"
            data-testid="gnc-alerts-inspector-summary"
          >
            {{ alertsInspectorHeaderSummary }}
          </p>
        </div>
        <button
          type="button"
          class="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded border border-line/60 text-text-secondary transition-colors hover:border-accent/45 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent xl:h-9 xl:w-9"
          :aria-label="t('gncLiveLab.alertHierarchy.closeInspector')"
          :title="t('gncLiveLab.alertHierarchy.closeInspector')"
          data-testid="gnc-alerts-inspector-close"
          @click="closeAlertsInspector()"
        >
          <X :size="15" :stroke-width="1.8" aria-hidden="true" />
        </button>
      </header>

      <div
        class="min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-gutter:stable] [scrollbar-width:thin]"
        data-scroll-owner="alerts-inspector"
        data-testid="gnc-alerts-inspector-scroll"
      >
        <GncAlertHierarchy
          :alerts="operatorAlerts"
          embedded
          @alert-activate="onAlertActivate"
        />
      </div>
    </aside>

    <section
      v-if="focusedChartDefinition"
      ref="focusWorkspaceEl"
      class="absolute inset-0 z-50 flex min-h-0 flex-col border border-accent/45 bg-graphite-deeper shadow-[0_18px_70px_rgba(0,0,0,0.72)]"
      role="dialog"
      aria-modal="true"
      :aria-label="`${t('gncLiveLab.chartFocusTitle')}: ${focusedChartTitle}`"
      :data-chart-id="focusedChartDefinition.id"
      data-testid="gnc-chart-focus-workspace"
    >
      <header
        class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line/70 bg-black/25 px-3 py-2"
      >
        <div class="w-full min-w-0 sm:w-auto sm:flex-1">
          <p class="text-[10px] uppercase tracking-[0.15em] text-accent">
            {{ t("gncLiveLab.chartFocusTitle") }}
          </p>
          <h4
            class="whitespace-normal break-words text-xs font-medium uppercase tracking-wide text-text-primary"
            data-testid="gnc-chart-focus-title"
          >
            {{ focusedChartTitle }}
          </h4>
        </div>

        <div
          class="flex w-full flex-wrap items-center justify-end gap-1 sm:w-auto"
          role="toolbar"
          :aria-label="t('gncLiveLab.chartFocusTools')"
        >
          <button
            ref="focusZoomButtonEl"
            type="button"
            :class="[
              'inline-flex h-8 items-center gap-1.5 rounded border px-2.5 text-[11px] transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
              focusTool === 'zoom'
                ? 'border-accent/60 bg-accent/12 text-accent'
                : 'border-line/70 text-text-secondary hover:border-accent/40 hover:text-accent',
            ]"
            :aria-pressed="focusTool === 'zoom'"
            data-testid="gnc-chart-tool-zoom"
            @click="setFocusTool('zoom')"
          >
            <ZoomIn :size="13" :stroke-width="1.8" aria-hidden="true" />
            {{ t("gncLiveLab.chartToolZoom") }}
          </button>
          <button
            type="button"
            :class="[
              'inline-flex h-8 items-center gap-1.5 rounded border px-2.5 text-[11px] transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
              focusTool === 'pan'
                ? 'border-accent/60 bg-accent/12 text-accent'
                : 'border-line/70 text-text-secondary hover:border-accent/40 hover:text-accent',
            ]"
            :aria-pressed="focusTool === 'pan'"
            data-testid="gnc-chart-tool-pan"
            @click="setFocusTool('pan')"
          >
            <Hand :size="13" :stroke-width="1.8" aria-hidden="true" />
            {{ t("gncLiveLab.chartToolPan") }}
          </button>
          <button
            type="button"
            class="inline-flex h-8 items-center gap-1.5 rounded border border-line/70 px-2.5 text-[11px] text-text-secondary transition-colors hover:border-accent/40 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            data-testid="gnc-chart-tool-reset"
            @click="resetFocusedChart"
          >
            <Scan :size="13" :stroke-width="1.8" aria-hidden="true" />
            {{ t("gncLiveLab.chartToolReset") }}
          </button>
          <label
            v-if="!focusedChartDefinition.is3d"
            class="inline-flex h-8 items-center gap-1.5 rounded border border-line/70 bg-black/20 px-2 text-[11px] text-text-secondary focus-within:border-accent/50"
          >
            <span class="sr-only">
              {{ t("gncLiveLab.chartFocusAddLayer") }}
            </span>
            <LineChart :size="13" :stroke-width="1.8" aria-hidden="true" />
            <select
              class="max-w-[12rem] bg-transparent text-[11px] text-text-secondary outline-none disabled:cursor-not-allowed disabled:opacity-45"
              :aria-label="t('gncLiveLab.chartFocusAddLayer')"
              :disabled="focusedLayerCandidates.length === 0"
              data-testid="gnc-focus-layer-select"
              @change="onFocusedLayerSelect"
            >
              <option value="">
                {{ t("gncLiveLab.chartFocusAddLayer") }}
              </option>
              <option
                v-for="chart in focusedLayerCandidates"
                :key="chart.id"
                :value="chart.id"
              >
                {{ t(`gncLiveLab.${chart.titleKey}`) }}
              </option>
            </select>
          </label>
          <button
            type="button"
            class="ml-1 inline-flex h-8 items-center gap-1.5 rounded border border-line/70 px-2.5 text-[11px] text-text-secondary transition-colors hover:border-accent/40 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :aria-label="t('gncLiveLab.chartFocusClose')"
            data-testid="gnc-chart-focus-close"
            @click="closeChartFocus"
          >
            <X :size="14" :stroke-width="1.8" aria-hidden="true" />
            {{ t("gncLiveLab.chartFocusClose") }}
          </button>
        </div>
      </header>

      <div
        v-if="focusedLayerCharts.length > 0"
        class="flex shrink-0 flex-wrap items-center gap-2 border-b border-line/50 bg-black/15 px-3 py-1.5 text-[11px] text-text-tertiary"
        data-testid="gnc-focus-layer-chips"
      >
        <span class="uppercase tracking-[0.14em]">
          {{ t("gncLiveLab.chartFocusLayers") }}
        </span>
        <button
          v-for="chart in focusedLayerCharts"
          :key="chart.id"
          type="button"
          class="inline-flex items-center gap-1 rounded-full border border-accent/35 bg-accent/10 px-2 py-0.5 text-accent transition-colors hover:border-accent/70 hover:bg-accent/15 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :aria-label="
            t('gncLiveLab.chartFocusRemoveLayer', {
              chart: t(`gncLiveLab.${chart.titleKey}`),
            })
          "
          :data-layer-id="chart.id"
          data-testid="gnc-focus-layer-chip"
          @click="removeFocusedLayer(chart.id)"
        >
          <span>{{ t(`gncLiveLab.${chart.titleKey}`) }}</span>
          <X :size="11" :stroke-width="1.8" aria-hidden="true" />
        </button>
      </div>

      <div
        ref="focusPlotEl"
        class="min-h-[220px] w-full flex-1 overflow-hidden bg-[#060708]"
        data-plotly-host="gnc-live-focused-chart"
      />

      <GncMomentInspector
        v-if="momentInspectorSnapshot"
        layout="focus"
        :snapshot="momentInspectorSnapshot"
        :pinned="cursorPinned"
        :source-title="cursorSourceTitle"
        :explanation="momentExplanation"
        @release="linkedCursor.release"
        @show-evidence="showMomentEvidence"
      />

      <footer
        class="flex shrink-0 flex-wrap items-center gap-x-5 gap-y-1 border-t border-line/60 bg-black/20 px-3 py-2 text-[11px] text-text-tertiary"
      >
        <span class="flex items-center gap-1.5">
          <span class="inline-block h-px w-4 bg-accent" aria-hidden="true" />
          {{ t("gncLiveLab.legendCurrent") }}
        </span>
        <span class="flex items-center gap-1.5">
          <span
            class="inline-block h-px w-4"
            style="
              background: repeating-linear-gradient(
                to right,
                #8a929e 0 5px,
                transparent 5px 8px
              );
            "
            aria-hidden="true"
          />
          {{ referenceDisplayLabel }}
        </span>
        <span class="ml-auto text-text-muted">
          {{ t("gncLiveLab.chartFocusEscapeHint") }}
        </span>
      </footer>
    </section>
  </section>
</template>

<style scoped>
.canvas-evidence-card[data-selected-evidence="true"] {
  border-inline-start-color: rgba(79, 184, 214, 0.78);
  border-inline-start-width: 2px;
  background-color: rgba(79, 184, 214, 0.045);
  box-shadow: inset 0 1px 0 rgba(79, 184, 214, 0.12);
}

.analysis-drawer-resize-handle {
  inset-inline-start: 0;
}

.alerts-inspector-resize-handle {
  inset-inline-start: 0;
}
</style>
