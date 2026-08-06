// SPDX-License-Identifier: Apache-2.0
import type { GncTimeBasis, GncWorkMode } from "@/types/gncOperatorInterface";

export const GNC_CHART_PAGES = [
  "reference",
  "overview",
  "trajectory",
  "gnc",
  "diag",
  "aero",
  "terminal",
  "sensor",
] as const;
export type GncChartPage = (typeof GNC_CHART_PAGES)[number];

export const GNC_CHART_IDS = [
  "range-altitude",
  "trajectory-3d",
  "accel",
  "attitude",
  "omega",
  "fins",
  "guidance",
  "control",
  "actuator-trace",
  "nav-health",
  "controller-diag",
  "margins",
  "environment",
  "aero-coeff",
  "body-loads",
  "los-rate",
  "zem",
  "tgo",
  "closing",
  "min-range",
  "los-rejections",
  "program-timeline",
  "seeker-los",
  "target-accel",
  "sensor-actuator",
  "seeker-gate",
  "mission-reference-channel",
  "mission-runtime-lateral",
  "mission-runtime-control",
] as const;
export type GncChartId = (typeof GNC_CHART_IDS)[number];

export type GncChartCursorBehavior =
  | "temporal"
  | "spatial-2d"
  | "spatial-3d";

export interface GncChartAxisContract {
  readonly semanticRole: string;
  readonly unit: string;
  readonly frame: string;
}

export type GncChartNormalizationPolicy =
  | {
      readonly kind: "authoritative-limit";
      readonly source: string;
    }
  | {
      readonly kind: "unavailable";
      readonly reason: string;
    };

export type GncChartStackingPolicy =
  | { readonly policy: "prohibited" }
  | { readonly policy: "waived"; readonly rationale: string };

export interface GncChartContract {
  readonly id: GncChartId;
  readonly page: GncChartPage;
  readonly decisionQuestions: readonly GncWorkMode[];
  readonly description: string;
  readonly signalSource: string;
  readonly x: GncChartAxisContract;
  readonly y: GncChartAxisContract;
  readonly cadence: string;
  readonly timeBasis: GncTimeBasis;
  readonly comparability: string;
  readonly normalization: GncChartNormalizationPolicy;
  readonly stacking: GncChartStackingPolicy;
  readonly cursorBehavior: GncChartCursorBehavior;
}

export interface GncChartPreset {
  readonly id: GncWorkMode;
  readonly questionLabel: string;
  readonly initialPage: GncChartPage;
  readonly chartOrder: readonly GncChartId[];
  readonly emphasizedEventDomains: readonly string[];
}

const NA_FRAME = "not-applicable";
const SIM_TIME: GncChartAxisContract = {
  semanticRole: "simulation elapsed time",
  unit: "s",
  frame: NA_FRAME,
};
const NO_NORMALIZATION: GncChartNormalizationPolicy = {
  kind: "unavailable",
  reason: "No authoritative like-for-like denominator is published.",
};
const NO_STACKING: GncChartStackingPolicy = { policy: "prohibited" };

function temporal(
  id: GncChartId,
  page: GncChartPage,
  decisionQuestions: readonly GncWorkMode[],
  description: string,
  signalSource: string,
  ySemanticRole: string,
  yUnit: string,
  yFrame = NA_FRAME,
  normalization: GncChartNormalizationPolicy = NO_NORMALIZATION,
): GncChartContract {
  return {
    id,
    page,
    decisionQuestions,
    description,
    signalSource,
    x: SIM_TIME,
    y: { semanticRole: ySemanticRole, unit: yUnit, frame: yFrame },
    cadence: "published display samples; nearest sample, no interpolation",
    timeBasis: "simulation_elapsed",
    comparability:
      "Current and reference are compared only at their independently resolved nearest published times.",
    normalization,
    stacking: NO_STACKING,
    cursorBehavior: "temporal",
  };
}

function deepFreeze<T>(value: T): T {
  if (typeof value !== "object" || value === null || Object.isFrozen(value)) {
    return value;
  }
  for (const child of Object.values(value as Record<string, unknown>)) {
    deepFreeze(child);
  }
  return Object.freeze(value);
}

const contracts: GncChartContract[] = [
  {
    id: "range-altitude",
    page: "overview",
    decisionQuestions: ["readiness", "compare", "evidence"],
    description: "Spatial altitude profile against horizontal range.",
    signalSource: "published trajectory samples",
    x: {
      semanticRole: "horizontal range",
      unit: "km",
      frame: "launch NED horizontal plane",
    },
    y: {
      semanticRole: "altitude above launch",
      unit: "km",
      frame: "launch-relative up",
    },
    cadence: "published trajectory samples",
    timeBasis: "simulation_elapsed",
    comparability:
      "Spatial geometry is compared in the shared launch frame; time is carried in customdata.",
    normalization: NO_NORMALIZATION,
    stacking: NO_STACKING,
    cursorBehavior: "spatial-2d",
  },
  {
    id: "trajectory-3d",
    page: "trajectory",
    decisionQuestions: ["compare", "evidence"],
    description: "Three-dimensional trajectory geometry.",
    signalSource: "published north/east/altitude trajectory samples",
    x: { semanticRole: "east position", unit: "km", frame: "launch NED" },
    y: { semanticRole: "north and up position", unit: "km", frame: "launch NED" },
    cadence: "published trajectory samples",
    timeBasis: "simulation_elapsed",
    comparability:
      "Only trajectories with finite coordinates in the same launch NED frame are overlaid.",
    normalization: NO_NORMALIZATION,
    stacking: NO_STACKING,
    cursorBehavior: "spatial-3d",
  },
  temporal(
    "accel",
    "overview",
    ["readiness", "compare", "diagnose"],
    "Vehicle acceleration and g-load history.",
    "published trajectory g-load",
    "acceleration load",
    "g",
    "body resultant",
    { kind: "authoritative-limit", source: "RunResponse.g_load.g_load_max_configured" },
  ),
  temporal(
    "attitude",
    "overview",
    ["compare", "diagnose"],
    "Published vehicle attitude history.",
    "published trajectory Euler attitude",
    "attitude",
    "deg",
    "body relative to launch NED",
  ),
  temporal(
    "omega",
    "gnc",
    ["diagnose", "evidence"],
    "Body angular-rate response.",
    "published trajectory omega_body",
    "body rate",
    "deg/s",
    "body FRD",
  ),
  temporal(
    "fins",
    "gnc",
    ["readiness", "diagnose", "evidence"],
    "Observed fin-deflection history.",
    "published trajectory fin_deflections",
    "fin deflection",
    "deg",
    "actuator local axis",
  ),
  temporal(
    "guidance",
    "gnc",
    ["compare", "diagnose", "evidence"],
    "Guidance command channels that drove control.",
    "closed-loop GNC guidance trace",
    "guidance command",
    "domain-specific",
    "launch NED or body, disclosed per trace",
  ),
  temporal(
    "control",
    "gnc",
    ["diagnose", "evidence"],
    "Controller force and moment commands.",
    "closed-loop GNC control trace",
    "control command",
    "N / N·m",
    "body FRD",
  ),
  temporal(
    "actuator-trace",
    "gnc",
    ["diagnose", "evidence"],
    "Commanded actuator channels and saturation.",
    "closed-loop GNC actuator trace",
    "actuator command",
    "rad / pulse",
    "actuator local axis",
  ),
  temporal(
    "nav-health",
    "diag",
    ["readiness", "diagnose", "evidence"],
    "Navigation innovation and covariance health.",
    "closed-loop GNC navigation trace",
    "navigation health metric",
    "mixed; trace labels authoritative",
    "launch NED",
  ),
  temporal(
    "controller-diag",
    "diag",
    ["diagnose", "evidence"],
    "Controller-family diagnostic state.",
    "closed-loop GNC controller diagnostics",
    "controller diagnostic",
    "controller-specific",
    "body FRD",
  ),
  temporal(
    "margins",
    "diag",
    ["readiness", "diagnose"],
    "Scheduled stability-margin evidence.",
    "stability margins sweep at flown conditions",
    "stability margin",
    "dB / deg",
  ),
  temporal(
    "environment",
    "aero",
    ["readiness", "compare", "diagnose"],
    "Mach and dynamic-pressure environment.",
    "published trajectory atmosphere samples",
    "Mach and dynamic pressure",
    "Mach / kPa",
    NA_FRAME,
    { kind: "authoritative-limit", source: "RunResponse.envelope.max_q_pa_configured" },
  ),
  temporal(
    "aero-coeff",
    "aero",
    ["compare", "diagnose"],
    "Aerodynamic coefficient response.",
    "published trajectory CA/CN/CM",
    "aerodynamic coefficient",
    "dimensionless",
    "body aerodynamic convention",
  ),
  temporal(
    "body-loads",
    "aero",
    ["readiness", "diagnose", "evidence"],
    "Body force and moment history.",
    "published trajectory forces_body/moments_body",
    "body load",
    "N / N·m",
    "body FRD",
  ),
  temporal(
    "los-rate",
    "terminal",
    ["diagnose", "evidence"],
    "Guidance line-of-sight rate by NED axis.",
    "closed-loop guidance LOS-rate trace",
    "line-of-sight rate",
    "deg/s",
    "launch NED",
  ),
  temporal(
    "zem",
    "terminal",
    ["compare", "diagnose", "evidence"],
    "Zero-effort-miss estimate.",
    "closed-loop optimal-PN diagnostics",
    "zero-effort miss",
    "m",
    "launch NED",
  ),
  temporal(
    "tgo",
    "terminal",
    ["diagnose", "evidence"],
    "Guidance time-to-go estimate.",
    "closed-loop guidance diagnostics",
    "time to go",
    "s",
  ),
  temporal(
    "closing",
    "terminal",
    ["diagnose", "evidence"],
    "Target-relative closing-speed estimate.",
    "closed-loop optimal-PN diagnostics",
    "closing speed",
    "m/s",
    "target line of sight",
  ),
  temporal(
    "min-range",
    "terminal",
    ["readiness", "compare", "evidence"],
    "Published minimum target range and terminal events.",
    "closed-loop guidance diagnostics and miss report",
    "minimum range",
    "m",
    "target relative",
  ),
  temporal(
    "los-rejections",
    "terminal",
    ["diagnose", "evidence"],
    "Cumulative rejected LOS measurements.",
    "closed-loop guidance diagnostics",
    "rejection count",
    "count",
  ),
  temporal(
    "program-timeline",
    "terminal",
    ["compare", "diagnose", "evidence"],
    "Effective guidance-program activation windows.",
    "RunResponse.guidance_program_effective",
    "guidance program segment",
    "categorical",
  ),
  temporal(
    "seeker-los",
    "sensor",
    ["diagnose", "evidence"],
    "Measured and geometric LOS-rate evidence.",
    "closed-loop navigation and guidance traces",
    "line-of-sight rate",
    "deg/s",
    "launch NED",
  ),
  temporal(
    "target-accel",
    "sensor",
    ["diagnose", "evidence"],
    "Estimated target acceleration.",
    "closed-loop navigation target-acceleration estimate",
    "target acceleration",
    "m/s²",
    "launch NED",
  ),
  temporal(
    "sensor-actuator",
    "sensor",
    ["diagnose", "evidence"],
    "Measured actuator position against command.",
    "closed-loop navigation and actuator traces",
    "actuator position and command",
    "rad",
    "actuator local axis",
  ),
  temporal(
    "seeker-gate",
    "sensor",
    ["readiness", "diagnose", "evidence"],
    "Seeker gating state.",
    "closed-loop navigation trace",
    "seeker gate",
    "boolean state",
  ),
  temporal(
    "mission-reference-channel",
    "reference",
    ["compare", "evidence"],
    "Mission reference against runtime tracking.",
    "accepted mission reference package and runtime trace",
    "reference and measured channel",
    "channel-specific",
    "reference-defined",
  ),
  temporal(
    "mission-runtime-lateral",
    "reference",
    ["compare", "diagnose", "evidence"],
    "Runtime lateral-reference tracking.",
    "closed-loop fused-reserve reference trace",
    "lateral command and response",
    "m / m/s / g",
    "launch lateral axis",
  ),
  temporal(
    "mission-runtime-control",
    "reference",
    ["diagnose", "evidence"],
    "Runtime gains, commands, and control conventions.",
    "closed-loop fused-reserve reference trace",
    "runtime control state",
    "mixed; trace labels authoritative",
    "body convention disclosed in chart",
  ),
];

export const GNC_CHART_CONTRACTS: Readonly<
  Record<GncChartId, GncChartContract>
> = deepFreeze(
  Object.fromEntries(contracts.map((contract) => [contract.id, contract])) as Record<
    GncChartId,
    GncChartContract
  >,
);

export const GNC_CHART_PRESETS: Readonly<Record<GncWorkMode, GncChartPreset>> =
  deepFreeze({
    readiness: {
      id: "readiness",
      questionLabel: "Ready to run, and what constrains readiness?",
      initialPage: "overview",
      chartOrder: ["accel", "environment", "margins", "nav-health"],
      emphasizedEventDomains: ["limit", "end_state", "flight_phase"],
    },
    compare: {
      id: "compare",
      questionLabel: "Where does current behavior differ from reference?",
      initialPage: "reference",
      chartOrder: [
        "mission-reference-channel",
        "range-altitude",
        "attitude",
        "guidance",
      ],
      emphasizedEventDomains: ["comparison", "guidance_mode", "flight_phase"],
    },
    diagnose: {
      id: "diagnose",
      questionLabel: "Which subsystem first explains the deviation?",
      initialPage: "diag",
      chartOrder: ["nav-health", "controller-diag", "guidance", "fins"],
      emphasizedEventDomains: ["control_mode", "limit", "guidance_mode"],
    },
    evidence: {
      id: "evidence",
      questionLabel: "Which source proves the engineering claim?",
      initialPage: "terminal",
      chartOrder: ["program-timeline", "min-range", "los-rate", "seeker-los"],
      emphasizedEventDomains: ["end_state", "guidance_mode", "stage"],
    },
  });

export function getGncChartContract(chartId: GncChartId): GncChartContract {
  return GNC_CHART_CONTRACTS[chartId];
}

/**
 * J-GNC-NAV-COLLAPSE (Rule #94) — the chart tab strip used to render all seven
 * pages regardless of work mode, so it read as an independent navigation level
 * competing with the work-mode tabs. The preset already declares which charts
 * answer the active question; the pages those charts live on are therefore the
 * only tabs that belong in the primary strip. Remaining pages stay reachable
 * through an overflow menu so nothing becomes unreachable (Rule #49).
 *
 * Returns pages in canonical `GNC_CHART_PAGES` order, `initialPage` included.
 */
export function getPresetChartPages(
  mode: GncWorkMode,
): readonly GncChartPage[] {
  const preset = GNC_CHART_PRESETS[mode];
  const pages = new Set<GncChartPage>([preset.initialPage]);
  for (const chartId of preset.chartOrder) {
    pages.add(GNC_CHART_CONTRACTS[chartId].page);
  }
  return GNC_CHART_PAGES.filter((page) => pages.has(page));
}
