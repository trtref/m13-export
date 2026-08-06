// SPDX-License-Identifier: Apache-2.0
import type { EnvelopeReport, GLoadReport } from "@/api/sim";
import { isCanonicalFlightPhase } from "@/lib/gncEngineeringEvents";
import {
  readGncMomentMetricValue,
  type GncMomentMetricValueKey,
} from "@/lib/gncMomentExplanation";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";

export type GncIntervalMetricKey =
  | "altitude"
  | "speed"
  | "gLoad"
  | "pitch"
  | "mach"
  | "dynamicPressure"
  | "finDeflection";

export interface GncIntervalRunSidecars {
  gLoad: GLoadReport | null;
  envelope: EnvelopeReport | null;
}

export interface GncIntervalRange {
  startS: number;
  endS: number;
}

export interface GncIntervalMetricSummary {
  key: GncIntervalMetricKey;
  unit: string;
  decimals: number;
  count: number;
  min: number | null;
  max: number | null;
  mean: number | null;
  delta: number | null;
  ratePerS: number | null;
  firstTimeS: number | null;
  lastTimeS: number | null;
}

export interface GncIntervalMetricComparison {
  key: GncIntervalMetricKey;
  unit: string;
  decimals: number;
  current: GncIntervalMetricSummary;
  reference: GncIntervalMetricSummary | null;
}

export type GncIntervalLimitKey = "gLoad" | "dynamicPressure";

export type GncIntervalLimitSummary =
  | {
      key: GncIntervalLimitKey;
      unit: string;
      decimals: number;
      kind: "missing" | "disabled";
    }
  | {
      key: GncIntervalLimitKey;
      unit: string;
      decimals: number;
      kind: "configured";
      configuredValue: number;
      exceedanceSampleCount: number;
      sampleBoundedDurationS: number | null;
      peakValue: number | null;
      peakTimeS: number | null;
      peakMargin: number | null;
    };

export interface GncIntervalPhaseTransition {
  timeS: number;
  fromPhase: TelemetrySample["phase"];
  toPhase: TelemetrySample["phase"];
}

export type GncIntervalAnalysis =
  | {
      kind: "unavailable";
      requestedStartS: number;
      requestedEndS: number;
      reason: "invalid-range" | "no-current-samples";
    }
  | {
      kind: "available";
      requestedStartS: number;
      requestedEndS: number;
      currentCoverageStartS: number;
      currentCoverageEndS: number;
      durationS: number;
      currentSampleCount: number;
      referenceSampleCount: number;
      metrics: GncIntervalMetricComparison[];
      limits: GncIntervalLimitSummary[];
      transitions: GncIntervalPhaseTransition[];
      omittedTransitionCount: number;
    };

interface MetricDefinition {
  key: GncIntervalMetricKey & GncMomentMetricValueKey;
  unit: string;
  decimals: number;
}

const INTERVAL_METRICS: ReadonlyArray<MetricDefinition> = [
  { key: "altitude", unit: "m", decimals: 1 },
  { key: "speed", unit: "m/s", decimals: 1 },
  { key: "gLoad", unit: "g", decimals: 2 },
  { key: "pitch", unit: "deg", decimals: 2 },
  { key: "mach", unit: "—", decimals: 3 },
  { key: "dynamicPressure", unit: "kPa", decimals: 2 },
  { key: "finDeflection", unit: "deg", decimals: 2 },
];

const MAX_RENDERED_TRANSITIONS = 8;

function finiteOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function normalizeRange(range: GncIntervalRange): GncIntervalRange | null {
  if (!Number.isFinite(range.startS) || !Number.isFinite(range.endS)) {
    return null;
  }
  return {
    startS: Math.min(range.startS, range.endS),
    endS: Math.max(range.startS, range.endS),
  };
}

function samplesInside(
  dataset: TelemetryDataset | null,
  range: GncIntervalRange,
): TelemetrySample[] {
  if (!dataset) return [];
  return dataset.samples.filter(
    (sample) =>
      Number.isFinite(sample.t) &&
      sample.t >= range.startS &&
      sample.t <= range.endS,
  );
}

function summarizeMetric(
  samples: ReadonlyArray<TelemetrySample>,
  definition: MetricDefinition,
): GncIntervalMetricSummary {
  const points: { timeS: number; value: number; index: number }[] = [];
  samples.forEach((sample, index) => {
    const value = readGncMomentMetricValue(sample, definition.key);
    if (value === null || !Number.isFinite(value) || !Number.isFinite(sample.t)) {
      return;
    }
    points.push({ timeS: sample.t, value, index });
  });
  if (points.length === 0) {
    return {
      key: definition.key,
      unit: definition.unit,
      decimals: definition.decimals,
      count: 0,
      min: null,
      max: null,
      mean: null,
      delta: null,
      ratePerS: null,
      firstTimeS: null,
      lastTimeS: null,
    };
  }
  let min = points[0]!.value;
  let max = points[0]!.value;
  let sum = 0;
  for (const point of points) {
    min = Math.min(min, point.value);
    max = Math.max(max, point.value);
    sum += point.value;
  }
  const first = points[0]!;
  const last = points[points.length - 1]!;
  const delta = last.value - first.value;
  const dtS = last.timeS - first.timeS;
  return {
    key: definition.key,
    unit: definition.unit,
    decimals: definition.decimals,
    count: points.length,
    min,
    max,
    mean: sum / points.length,
    delta,
    ratePerS: dtS > 0 ? delta / dtS : null,
    firstTimeS: first.timeS,
    lastTimeS: last.timeS,
  };
}

function configuredLimitSummary(
  key: GncIntervalLimitKey,
  unit: string,
  decimals: number,
  configuredRaw: unknown,
  samples: ReadonlyArray<TelemetrySample>,
  readValue: (sample: TelemetrySample) => number | null,
): GncIntervalLimitSummary {
  const configured = finiteOrNull(configuredRaw);
  if (configured === null) return { key, unit, decimals, kind: "missing" };
  if (configured <= 0) return { key, unit, decimals, kind: "disabled" };

  const exceeding: { timeS: number; value: number; index: number }[] = [];
  samples.forEach((sample, index) => {
    if (!Number.isFinite(sample.t)) return;
    const value = readValue(sample);
    if (value === null || !Number.isFinite(value) || value <= configured) {
      return;
    }
    exceeding.push({ timeS: sample.t, value, index });
  });

  let peak = exceeding[0] ?? null;
  for (const point of exceeding) {
    if (
      peak === null ||
      point.value > peak.value ||
      (point.value === peak.value &&
        (point.timeS < peak.timeS ||
          (point.timeS === peak.timeS && point.index < peak.index)))
    ) {
      peak = point;
    }
  }

  const first = exceeding[0] ?? null;
  const last = exceeding[exceeding.length - 1] ?? null;
  return {
    key,
    unit,
    decimals,
    kind: "configured",
    configuredValue: configured,
    exceedanceSampleCount: exceeding.length,
    sampleBoundedDurationS:
      first && last && last.timeS >= first.timeS ? last.timeS - first.timeS : null,
    peakValue: peak?.value ?? null,
    peakTimeS: peak?.timeS ?? null,
    peakMargin: peak ? configured - peak.value : null,
  };
}

function phaseTransitions(
  samples: ReadonlyArray<TelemetrySample>,
): {
  transitions: GncIntervalPhaseTransition[];
  omittedTransitionCount: number;
} {
  const transitions: GncIntervalPhaseTransition[] = [];
  for (let index = 1; index < samples.length; index += 1) {
    const previous = samples[index - 1]!;
    const current = samples[index]!;
    if (
      !Number.isFinite(current.t) ||
      !isCanonicalFlightPhase(previous.phase) ||
      !isCanonicalFlightPhase(current.phase) ||
      previous.phase === current.phase
    ) {
      continue;
    }
    transitions.push({
      timeS: current.t,
      fromPhase: previous.phase,
      toPhase: current.phase,
    });
  }
  return {
    transitions: transitions.slice(0, MAX_RENDERED_TRANSITIONS),
    omittedTransitionCount: Math.max(
      0,
      transitions.length - MAX_RENDERED_TRANSITIONS,
    ),
  };
}

export function deriveGncIntervalAnalysis(
  current: TelemetryDataset | null,
  reference: TelemetryDataset | null,
  range: GncIntervalRange | null,
  sidecars: GncIntervalRunSidecars,
): GncIntervalAnalysis | null {
  if (!range) return null;
  const normalized = normalizeRange(range);
  if (!normalized) {
    return {
      kind: "unavailable",
      requestedStartS: range.startS,
      requestedEndS: range.endS,
      reason: "invalid-range",
    };
  }

  const currentSamples = samplesInside(current, normalized);
  if (currentSamples.length === 0) {
    return {
      kind: "unavailable",
      requestedStartS: normalized.startS,
      requestedEndS: normalized.endS,
      reason: "no-current-samples",
    };
  }

  const referenceSamples = samplesInside(reference, normalized);
  const metrics = INTERVAL_METRICS.map<GncIntervalMetricComparison>(
    (definition) => ({
      key: definition.key,
      unit: definition.unit,
      decimals: definition.decimals,
      current: summarizeMetric(currentSamples, definition),
      reference:
        referenceSamples.length > 0
          ? summarizeMetric(referenceSamples, definition)
          : null,
    }),
  );

  const transitions = phaseTransitions(currentSamples);
  const coverageStart = currentSamples[0]!.t;
  const coverageEnd = currentSamples[currentSamples.length - 1]!.t;
  return {
    kind: "available",
    requestedStartS: normalized.startS,
    requestedEndS: normalized.endS,
    currentCoverageStartS: coverageStart,
    currentCoverageEndS: coverageEnd,
    durationS: Math.max(0, coverageEnd - coverageStart),
    currentSampleCount: currentSamples.length,
    referenceSampleCount: referenceSamples.length,
    metrics,
    limits: [
      configuredLimitSummary(
        "gLoad",
        "g",
        2,
        sidecars.gLoad?.g_load_max_configured,
        currentSamples,
        (sample) => readGncMomentMetricValue(sample, "gLoad"),
      ),
      configuredLimitSummary(
        "dynamicPressure",
        "kPa",
        2,
        sidecars.envelope?.max_q_pa_configured === undefined
          ? undefined
          : sidecars.envelope.max_q_pa_configured / 1000,
        currentSamples,
        (sample) => readGncMomentMetricValue(sample, "dynamicPressure"),
      ),
    ],
    transitions: transitions.transitions,
    omittedTransitionCount: transitions.omittedTransitionCount,
  };
}
