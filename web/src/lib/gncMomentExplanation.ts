// SPDX-License-Identifier: Apache-2.0
import type { EnvelopeReport, GLoadReport } from "@/api/sim";
import { isCanonicalFlightPhase } from "@/lib/gncEngineeringEvents";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";
import { closestSampleIndex } from "@/lib/telemetry-index";

export type GncMomentExplanationMetricKey =
  | "altitude"
  | "gLoad"
  | "dynamicPressure"
  | "finDeflection";

export type GncMomentEvidenceChartId =
  | "range-altitude"
  | "accel"
  | "environment"
  | "fins";

export type GncMomentMetricValueKey =
  | GncMomentExplanationMetricKey
  | "speed"
  | "pitch"
  | "mach";

export interface GncMomentRunSidecars {
  gLoad: GLoadReport | null;
  envelope: EnvelopeReport | null;
}

export interface GncMomentSequencePoint {
  timeS: number | null;
  value: number | null;
}

export type GncMomentLimitContext =
  | { kind: "none" }
  | { kind: "missing" }
  | { kind: "disabled" }
  | {
      kind: "configured";
      configuredValue: number;
      remainingMargin: number | null;
      violated: boolean;
      violationReason: EnvelopeReport["violation_reason"] | null;
      fullRatePeakValue: number | null;
      fullRatePeakTimeS: number | null;
    };

export interface GncMomentMetricContext {
  key: GncMomentExplanationMetricKey;
  chartId: GncMomentEvidenceChartId;
  unit: string;
  decimals: number;
  before: GncMomentSequencePoint | null;
  pinned: GncMomentSequencePoint;
  after: GncMomentSequencePoint | null;
  signedRatePerS: number | null;
  limit: GncMomentLimitContext;
  disclosure: "published-sample" | "published-max-fin-magnitude";
}

export type GncPublishedPhaseContext =
  | { kind: "unavailable" }
  | {
      kind: "first-published";
      currentPhase: TelemetrySample["phase"];
      adjacentPhase: TelemetrySample["phase"];
    }
  | {
      kind: "next-published";
      currentPhase: TelemetrySample["phase"];
      adjacentPhase: TelemetrySample["phase"];
    }
  | {
      kind: "current";
      currentPhase: TelemetrySample["phase"];
    };

export interface GncMomentExplanation {
  selectedSampleIndex: number;
  selectedSampleTimeS: number;
  phase: GncPublishedPhaseContext;
  metrics: GncMomentMetricContext[];
}

interface ExplanationMetricDefinition {
  key: GncMomentExplanationMetricKey;
  chartId: GncMomentEvidenceChartId;
  unit: string;
  decimals: number;
  disclosure: GncMomentMetricContext["disclosure"];
}

const EXPLANATION_METRICS: ReadonlyArray<ExplanationMetricDefinition> = [
  {
    key: "altitude",
    chartId: "range-altitude",
    unit: "m",
    decimals: 1,
    disclosure: "published-sample",
  },
  {
    key: "gLoad",
    chartId: "accel",
    unit: "g",
    decimals: 2,
    disclosure: "published-sample",
  },
  {
    key: "dynamicPressure",
    chartId: "environment",
    unit: "kPa",
    decimals: 2,
    disclosure: "published-sample",
  },
  {
    key: "finDeflection",
    chartId: "fins",
    unit: "deg",
    decimals: 2,
    disclosure: "published-max-fin-magnitude",
  },
];

function finiteOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function maxAbsPublishedFinDeflectionDeg(
  sample: TelemetrySample,
): number | null {
  if (!Array.isArray(sample.fin_deflections)) return null;
  let maximumRad: number | null = null;
  for (const finRad of sample.fin_deflections) {
    if (!Number.isFinite(finRad)) continue;
    const magnitudeRad = Math.abs(finRad);
    maximumRad =
      maximumRad === null ? magnitudeRad : Math.max(maximumRad, magnitudeRad);
  }
  return maximumRad === null ? null : (maximumRad * 180) / Math.PI;
}

/** Single source for values shared by the legacy inspector table and context strip. */
export function readGncMomentMetricValue(
  sample: TelemetrySample,
  key: GncMomentMetricValueKey,
): number | null {
  switch (key) {
    case "altitude":
      return finiteOrNull(sample.alt);
    case "speed":
      return finiteOrNull(sample.speed);
    case "gLoad":
      return finiteOrNull(sample.g);
    case "pitch":
      return finiteOrNull(sample.pitch);
    case "mach":
      return finiteOrNull(sample.mach);
    case "dynamicPressure": {
      const pressurePa = finiteOrNull(sample.q);
      return pressurePa === null ? null : pressurePa / 1000;
    }
    case "finDeflection":
      return maxAbsPublishedFinDeflectionDeg(sample);
  }
}

function sequencePoint(
  sample: TelemetrySample | undefined,
  key: GncMomentExplanationMetricKey,
): GncMomentSequencePoint | null {
  if (!sample) return null;
  return {
    timeS: finiteOrNull(sample.t),
    value: readGncMomentMetricValue(sample, key),
  };
}

function validPoint(
  point: GncMomentSequencePoint | null,
): point is { timeS: number; value: number } {
  return point !== null && point.timeS !== null && point.value !== null;
}

export function signedLocalRate(
  before: GncMomentSequencePoint | null,
  pinned: GncMomentSequencePoint,
  after: GncMomentSequencePoint | null,
  selectedIndex: number,
  sampleCount: number,
): number | null {
  if (selectedIndex > 0 && selectedIndex < sampleCount - 1) {
    if (!validPoint(before) || !validPoint(pinned) || !validPoint(after)) {
      return null;
    }
    if (!(before.timeS < pinned.timeS && pinned.timeS < after.timeS)) {
      return null;
    }
    const dtS = after.timeS - before.timeS;
    return (after.value - before.value) / dtS;
  }
  if (selectedIndex === 0 && validPoint(pinned) && validPoint(after)) {
    const dtS = after.timeS - pinned.timeS;
    return dtS > 0 ? (after.value - pinned.value) / dtS : null;
  }
  if (
    selectedIndex === sampleCount - 1 &&
    validPoint(before) &&
    validPoint(pinned)
  ) {
    const dtS = pinned.timeS - before.timeS;
    return dtS > 0 ? (pinned.value - before.value) / dtS : null;
  }
  return null;
}

export function derivePublishedPhaseContext(
  samples: ReadonlyArray<TelemetrySample>,
  selectedIndex: number,
): GncPublishedPhaseContext {
  const current = samples[selectedIndex];
  if (!current || !isCanonicalFlightPhase(current.phase)) {
    return { kind: "unavailable" };
  }
  const previous = samples[selectedIndex - 1];
  if (
    previous &&
    isCanonicalFlightPhase(previous.phase) &&
    previous.phase !== current.phase
  ) {
    return {
      kind: "first-published",
      currentPhase: current.phase,
      adjacentPhase: previous.phase,
    };
  }
  const next = samples[selectedIndex + 1];
  if (
    next &&
    isCanonicalFlightPhase(next.phase) &&
    next.phase !== current.phase
  ) {
    return {
      kind: "next-published",
      currentPhase: current.phase,
      adjacentPhase: next.phase,
    };
  }
  return { kind: "current", currentPhase: current.phase };
}

function configuredLimit(
  configuredValue: unknown,
  selectedValue: number | null,
  fullRatePeakValue: unknown,
  fullRatePeakTimeS: unknown,
  violated: unknown,
  violationReason: EnvelopeReport["violation_reason"] | null,
): GncMomentLimitContext {
  const configured = finiteOrNull(configuredValue);
  if (configured === 0) return { kind: "disabled" };
  if (configured === null || configured < 0) return { kind: "missing" };
  return {
    kind: "configured",
    configuredValue: configured,
    remainingMargin: selectedValue === null ? null : configured - selectedValue,
    violated: violated === true,
    violationReason,
    fullRatePeakValue: finiteOrNull(fullRatePeakValue),
    fullRatePeakTimeS: finiteOrNull(fullRatePeakTimeS),
  };
}

function limitContext(
  key: GncMomentExplanationMetricKey,
  selectedValue: number | null,
  sidecars: GncMomentRunSidecars | null,
): GncMomentLimitContext {
  if (key === "altitude" || key === "finDeflection") {
    return { kind: "none" };
  }
  if (!sidecars) return { kind: "missing" };
  if (key === "gLoad") {
    const report = sidecars.gLoad;
    if (!report) return { kind: "missing" };
    return configuredLimit(
      report.g_load_max_configured,
      selectedValue,
      report.peak_g_load,
      report.peak_time_s,
      report.violated,
      null,
    );
  }
  const report = sidecars.envelope;
  if (!report) return { kind: "missing" };
  return configuredLimit(
    finiteOrNull(report.max_q_pa_configured) === null
      ? null
      : report.max_q_pa_configured / 1000,
    selectedValue,
    finiteOrNull(report.peak_q_pa) === null ? null : report.peak_q_pa / 1000,
    null,
    report.violated,
    report.violation_reason || null,
  );
}

export function deriveGncMomentExplanation(
  dataset: TelemetryDataset | null,
  selectedTimeS: number | null,
  sidecars: GncMomentRunSidecars | null,
): GncMomentExplanation | null {
  if (!dataset || dataset.samples.length === 0) return null;
  if (selectedTimeS === null || !Number.isFinite(selectedTimeS)) return null;
  const selectedSampleIndex = closestSampleIndex(
    dataset.samples,
    selectedTimeS,
  );
  const selectedSample = dataset.samples[selectedSampleIndex];
  if (!selectedSample || !Number.isFinite(selectedSample.t)) return null;
  const beforeSample = dataset.samples[selectedSampleIndex - 1];
  const afterSample = dataset.samples[selectedSampleIndex + 1];
  const metrics = EXPLANATION_METRICS.map<GncMomentMetricContext>(
    (definition) => {
      const before = sequencePoint(beforeSample, definition.key);
      const pinned = sequencePoint(selectedSample, definition.key)!;
      const after = sequencePoint(afterSample, definition.key);
      return {
        ...definition,
        before,
        pinned,
        after,
        signedRatePerS: signedLocalRate(
          before,
          pinned,
          after,
          selectedSampleIndex,
          dataset.samples.length,
        ),
        limit: limitContext(definition.key, pinned.value, sidecars),
      };
    },
  );
  return {
    selectedSampleIndex,
    selectedSampleTimeS: selectedSample.t,
    phase: derivePublishedPhaseContext(dataset.samples, selectedSampleIndex),
    metrics,
  };
}
