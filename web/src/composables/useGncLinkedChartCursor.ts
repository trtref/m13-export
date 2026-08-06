// SPDX-License-Identifier: Apache-2.0
import { computed, ref } from "vue";

import { guidanceProgramTimeline } from "@/lib/gncTerminalMetrics";
import { readGncMomentMetricValue } from "@/lib/gncMomentExplanation";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";
import { closestSampleIndex } from "@/lib/telemetry-index";
import type { GncTimeBasis } from "@/types/gncOperatorInterface";

export type MomentMetricKey =
  | "horizontalRange"
  | "altitude"
  | "speed"
  | "gLoad"
  | "heading"
  | "pitch"
  | "mach"
  | "dynamicPressure"
  | "finDeflection";

export interface MomentMetricRow {
  key: MomentMetricKey;
  current: number | null;
  reference: number | null;
  delta: number | null;
  unit: string;
  decimals: number;
}

export interface NearestTelemetryMoment {
  sample: TelemetrySample;
  sampleTimeS: number;
  sampleIndex: number;
}

export interface MomentInspectorSnapshot {
  selectedTimeS: number;
  currentSampleTimeS: number | null;
  referenceSampleTimeS: number | null;
  phase: string | null;
  guidanceLaw: string | null;
  rows: MomentMetricRow[];
}

export interface GncTimeWindow {
  readonly startS: number;
  readonly endS: number;
}

export interface GncTemporalMutationOptions {
  readonly eventId?: string | null;
  /**
   * Revision observed by an asynchronous consumer. Mutations from an older
   * revision are rejected so a late Plotly callback cannot rewind the lab.
   */
  readonly observedRevision?: number;
}

export function nearestTelemetryMoment(
  dataset: TelemetryDataset | null,
  targetTimeS: number | null,
): NearestTelemetryMoment | null {
  if (!dataset || dataset.samples.length === 0) return null;
  if (targetTimeS === null || !Number.isFinite(targetTimeS)) return null;
  const sampleIndex = closestSampleIndex(dataset.samples, targetTimeS);
  const sample = dataset.samples[sampleIndex];
  if (!sample || !Number.isFinite(sample.t)) return null;
  return { sample, sampleTimeS: sample.t, sampleIndex };
}

function activeGuidanceLaw(
  dataset: TelemetryDataset | null,
  selectedTimeS: number,
): string | null {
  const effective = dataset?.meta.guidanceProgramEffective;
  if (!dataset || !effective) return null;
  const runEndS = dataset.meta.durationSec ?? dataset.samples.at(-1)?.t ?? 0;
  const bars = guidanceProgramTimeline(effective, runEndS);
  let active: string | null = null;
  for (const bar of bars) {
    if (
      !bar.activated ||
      !Number.isFinite(bar.startS) ||
      !Number.isFinite(bar.endS)
    ) {
      continue;
    }
    if (selectedTimeS >= bar.startS && selectedTimeS <= bar.endS) {
      active = bar.law_id;
    }
  }
  if (active !== null) return active;
  if (effective.source === "single_law_default") {
    return effective.segments[0]?.law_id ?? null;
  }
  return null;
}

interface MetricDefinition {
  key: MomentMetricKey;
  unit: string;
  decimals: number;
  read: (sample: TelemetrySample) => number | null;
}

const MOMENT_METRICS: ReadonlyArray<MetricDefinition> = [
  {
    key: "horizontalRange",
    unit: "km",
    decimals: 3,
    read: (sample) =>
      Number.isFinite(sample.north_m) && Number.isFinite(sample.east_m)
        ? Math.hypot(sample.north_m!, sample.east_m!) / 1000
        : null,
  },
  {
    key: "altitude",
    unit: "m",
    decimals: 1,
    read: (sample) => readGncMomentMetricValue(sample, "altitude"),
  },
  {
    key: "speed",
    unit: "m/s",
    decimals: 1,
    read: (sample) => readGncMomentMetricValue(sample, "speed"),
  },
  {
    key: "gLoad",
    unit: "g",
    decimals: 2,
    read: (sample) => readGncMomentMetricValue(sample, "gLoad"),
  },
  {
    key: "heading",
    unit: "deg",
    decimals: 2,
    read: (sample) => (Number.isFinite(sample.yaw) ? sample.yaw : null),
  },
  {
    key: "pitch",
    unit: "deg",
    decimals: 2,
    read: (sample) => readGncMomentMetricValue(sample, "pitch"),
  },
  {
    key: "mach",
    unit: "—",
    decimals: 3,
    read: (sample) => readGncMomentMetricValue(sample, "mach"),
  },
  {
    key: "dynamicPressure",
    unit: "kPa",
    decimals: 2,
    read: (sample) => readGncMomentMetricValue(sample, "dynamicPressure"),
  },
  {
    key: "finDeflection",
    unit: "deg",
    decimals: 2,
    read: (sample) => readGncMomentMetricValue(sample, "finDeflection"),
  },
];

export function buildMomentInspectorSnapshot(
  current: TelemetryDataset | null,
  reference: TelemetryDataset | null,
  selectedTimeS: number | null,
): MomentInspectorSnapshot | null {
  if (selectedTimeS === null || !Number.isFinite(selectedTimeS)) return null;
  const currentMoment = nearestTelemetryMoment(current, selectedTimeS);
  const referenceMoment = nearestTelemetryMoment(reference, selectedTimeS);
  if (!currentMoment && !referenceMoment) return null;
  const rows = MOMENT_METRICS.map<MomentMetricRow>((definition) => {
    const currentValue = currentMoment
      ? definition.read(currentMoment.sample)
      : null;
    const referenceValue = referenceMoment
      ? definition.read(referenceMoment.sample)
      : null;
    return {
      key: definition.key,
      current: currentValue,
      reference: referenceValue,
      delta:
        currentValue !== null && referenceValue !== null
          ? currentValue - referenceValue
          : null,
      unit: definition.unit,
      decimals: definition.decimals,
    };
  });
  const phase =
    currentMoment?.sample.phase ?? referenceMoment?.sample.phase ?? null;
  return {
    selectedTimeS,
    currentSampleTimeS: currentMoment?.sampleTimeS ?? null,
    referenceSampleTimeS: referenceMoment?.sampleTimeS ?? null,
    phase,
    guidanceLaw:
      activeGuidanceLaw(current, selectedTimeS) ??
      activeGuidanceLaw(reference, selectedTimeS),
    rows,
  };
}

export function useGncLinkedChartCursor() {
  const previewTimeS = ref<number | null>(null);
  const selectedTimeS = ref<number | null>(null);
  const sourceConsumer = ref<string | null>(null);
  const timeWindow = ref<GncTimeWindow | null>(null);
  const selectedEventId = ref<string | null>(null);
  const timeBasis = ref<GncTimeBasis>("simulation_elapsed");
  const datasetIdentity = ref<string | null>(null);
  const revision = ref(0);
  const windowRevision = ref(0);
  const consumedWindowRevision = new Map<string, number>();

  const cursorTimeS = computed(
    () => selectedTimeS.value ?? previewTimeS.value,
  );
  const pinned = computed(() => selectedTimeS.value !== null);
  // Compatibility alias for existing chart consumers.
  const sourceChartId = sourceConsumer;
  const hasCursor = computed(() => cursorTimeS.value !== null);

  function nextRevision(source: string | null): number {
    revision.value += 1;
    sourceConsumer.value = source;
    return revision.value;
  }

  function acceptsObservedRevision(observedRevision?: number): boolean {
    return (
      observedRevision === undefined || observedRevision >= revision.value
    );
  }

  function preview(
    timeS: number,
    consumerId: string,
    options: GncTemporalMutationOptions = {},
  ): boolean {
    if (pinned.value || !Number.isFinite(timeS)) return false;
    if (!acceptsObservedRevision(options.observedRevision)) return false;
    if (
      previewTimeS.value === timeS &&
      sourceConsumer.value === consumerId
    ) {
      return false;
    }
    previewTimeS.value = timeS;
    selectedEventId.value = options.eventId ?? null;
    nextRevision(consumerId);
    return true;
  }

  function pin(
    timeS: number,
    consumerId: string,
    options: GncTemporalMutationOptions = {},
  ): boolean {
    if (!Number.isFinite(timeS)) return false;
    if (!acceptsObservedRevision(options.observedRevision)) return false;
    selectedTimeS.value = timeS;
    previewTimeS.value = null;
    selectedEventId.value = options.eventId ?? null;
    nextRevision(consumerId);
    return true;
  }

  function clearPreview(): boolean {
    if (pinned.value) return false;
    if (previewTimeS.value === null) return false;
    previewTimeS.value = null;
    selectedEventId.value = null;
    nextRevision(null);
    return true;
  }

  function release(): void {
    if (
      selectedTimeS.value === null &&
      previewTimeS.value === null &&
      selectedEventId.value === null
    ) {
      return;
    }
    selectedTimeS.value = null;
    previewTimeS.value = null;
    selectedEventId.value = null;
    nextRevision(null);
  }

  function setTimeWindow(
    value: GncTimeWindow,
    consumerId: string,
    options: GncTemporalMutationOptions = {},
  ): boolean {
    if (
      !Number.isFinite(value.startS) ||
      !Number.isFinite(value.endS) ||
      value.startS === value.endS ||
      !acceptsObservedRevision(options.observedRevision)
    ) {
      return false;
    }
    const normalized = Object.freeze({
      startS: Math.min(value.startS, value.endS),
      endS: Math.max(value.startS, value.endS),
    });
    if (
      timeWindow.value?.startS === normalized.startS &&
      timeWindow.value.endS === normalized.endS
    ) {
      return false;
    }
    timeWindow.value = normalized;
    windowRevision.value = nextRevision(consumerId);
    consumedWindowRevision.set(consumerId, windowRevision.value);
    return true;
  }

  function clearTimeWindow(
    consumerId: string,
    options: GncTemporalMutationOptions = {},
  ): boolean {
    if (
      timeWindow.value === null ||
      !acceptsObservedRevision(options.observedRevision)
    ) {
      return false;
    }
    timeWindow.value = null;
    windowRevision.value = nextRevision(consumerId);
    consumedWindowRevision.set(consumerId, windowRevision.value);
    return true;
  }

  /**
   * Returns true once per consumer/revision. The source consumer is marked as
   * consumed when it authors a window, suppressing its own Plotly echo.
   */
  function shouldApplyWindow(
    consumerId: string,
    targetRevision = windowRevision.value,
  ): boolean {
    const consumed = consumedWindowRevision.get(consumerId) ?? -1;
    if (targetRevision <= consumed) return false;
    consumedWindowRevision.set(consumerId, targetRevision);
    return true;
  }

  function setDatasetIdentity(
    identity: string | null,
    basis: GncTimeBasis = "simulation_elapsed",
    consumerId = "dataset-identity",
  ): boolean {
    if (
      datasetIdentity.value === identity &&
      timeBasis.value === basis
    ) {
      return false;
    }
    datasetIdentity.value = identity;
    timeBasis.value = basis;
    selectedTimeS.value = null;
    previewTimeS.value = null;
    selectedEventId.value = null;
    timeWindow.value = null;
    const next = nextRevision(consumerId);
    windowRevision.value = next;
    consumedWindowRevision.clear();
    consumedWindowRevision.set(consumerId, next);
    return true;
  }

  return {
    cursorTimeS,
    previewTimeS,
    selectedTimeS,
    pinned,
    sourceConsumer,
    sourceChartId,
    hasCursor,
    timeWindow,
    selectedEventId,
    timeBasis,
    datasetIdentity,
    revision,
    windowRevision,
    preview,
    pin,
    clearPreview,
    release,
    setTimeWindow,
    clearTimeWindow,
    shouldApplyWindow,
    setDatasetIdentity,
  };
}
