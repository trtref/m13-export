/*
 * Copyright (c) 2026
 * All rights reserved.
 */
/**
 * Deterministic, renderer-only sampling for the GNC Plotly workspace.
 *
 * This module never changes telemetry values and never interpolates. It only
 * selects original rows, in original order, while pinning the operator-facing
 * evidence that uniform stride sampling can otherwise hide.
 */
import type {
  GncTraceSample,
  TelemetryDataset,
  TelemetrySample,
} from "./mock-telemetry";
import { RENDER_CAPS, downsampleSamples } from "./telemetry-downsample";

export const GNC_PLOTLY_POINT_BUDGET = RENDER_CAPS.plotly;

type NumericExtremum = {
  min: number;
  minIndex: number;
  max: number;
  maxIndex: number;
};

function collectNumericExtremaIndices(rows: ReadonlyArray<unknown>): number[] {
  const extrema = new Map<string, NumericExtremum>();

  const visit = (value: unknown, path: string, rowIndex: number): void => {
    if (typeof value === "number") {
      if (!Number.isFinite(value) || path === "t" || path === "tick") return;
      const current = extrema.get(path);
      if (!current) {
        extrema.set(path, {
          min: value,
          minIndex: rowIndex,
          max: value,
          maxIndex: rowIndex,
        });
        return;
      }
      if (value < current.min) {
        current.min = value;
        current.minIndex = rowIndex;
      }
      if (value > current.max) {
        current.max = value;
        current.maxIndex = rowIndex;
      }
      return;
    }
    if (value === null || typeof value !== "object") return;
    if (Array.isArray(value)) {
      for (let index = 0; index < value.length; index += 1) {
        visit(value[index], `${path}[${index}]`, rowIndex);
      }
      return;
    }
    for (const [key, child] of Object.entries(value)) {
      visit(child, path ? `${path}.${key}` : key, rowIndex);
    }
  };

  rows.forEach((row, index) => visit(row, "", index));
  const indices = new Set<number>();
  for (const item of extrema.values()) {
    indices.add(item.minIndex);
    indices.add(item.maxIndex);
  }
  return [...indices].sort((left, right) => left - right);
}

function transitionIndices<T>(
  rows: ReadonlyArray<T>,
  selectors: ReadonlyArray<(row: T) => unknown>,
): number[] {
  const indices = new Set<number>();
  const previous = new Array<unknown>(selectors.length);
  let initialized = false;
  rows.forEach((row, index) => {
    selectors.forEach((select, selectorIndex) => {
      const value = select(row);
      if (initialized && value !== previous[selectorIndex]) {
        // Preserve both sides of a discrete transition. Keeping only the
        // post-transition row lets Plotly draw a false ramp across the
        // discontinuity when the preceding row is removed by the stride.
        indices.add(Math.max(0, index - 1));
        indices.add(index);
      }
      previous[selectorIndex] = value;
    });
    initialized = true;
  });
  return [...indices].sort((left, right) => left - right);
}

function finiteEventTimes(dataset: TelemetryDataset): number[] {
  const values: unknown[] = [
    dataset.meta.timeOfCpaS,
    dataset.meta.timeOfTargetReachS,
    dataset.meta.impactEvent?.t_s,
  ];
  for (const segment of dataset.meta.guidanceProgramEffective?.segments ?? []) {
    values.push(segment.activated_at_s, segment.exited_at_s);
  }
  return [
    ...new Set(
      values.filter(
        (value): value is number =>
          typeof value === "number" && Number.isFinite(value),
      ),
    ),
  ].sort((left, right) => left - right);
}

function traceTransitionTimes(dataset: TelemetryDataset): number[] {
  const rows = dataset.gncTrace ?? [];
  const indices = transitionIndices(rows, [
    (row) => row.flight_phase,
    (row) => row.guidance.mode,
    (row) => row.control.diagnostic_kind,
    (row) => row.sat_flag,
    (row) => row.nav.seeker_gated,
  ]);
  return indices
    .map((index) => rows[index]?.t)
    .filter(
      (value): value is number =>
        typeof value === "number" && Number.isFinite(value),
    );
}

function nearestTimeIndices<T extends { t: number }>(
  rows: ReadonlyArray<T>,
  times: ReadonlyArray<number>,
): number[] {
  if (rows.length === 0 || times.length === 0) return [];
  const indices = new Set<number>();
  for (const time of times) {
    let low = 0;
    let high = rows.length - 1;
    while (low < high) {
      const mid = Math.floor((low + high) / 2);
      if (rows[mid]!.t < time) low = mid + 1;
      else high = mid;
    }
    const right = low;
    const left = Math.max(0, right - 1);
    const rightDelta = Math.abs(rows[right]!.t - time);
    const leftDelta = Math.abs(rows[left]!.t - time);
    indices.add(leftDelta <= rightDelta ? left : right);
  }
  return [...indices].sort((left, right) => left - right);
}

function selectRows<T>(
  rows: ReadonlyArray<T>,
  required: ReadonlyArray<number>,
  maxPoints: number,
): ReadonlyArray<T> {
  if (required.length > maxPoints) {
    throw new RangeError(
      `GNC Plotly mandatory-point count ${required.length} exceeds budget ${maxPoints}`,
    );
  }
  return downsampleSamples(rows, maxPoints, { stageEvents: required });
}

export function downsampleTelemetryForGncPlot(
  dataset: TelemetryDataset,
  maxPoints = GNC_PLOTLY_POINT_BUDGET,
  eventTimes: ReadonlyArray<number> = [],
): ReadonlyArray<TelemetrySample> {
  const rows = dataset.samples;
  if (rows.length <= maxPoints) return rows;
  const required = new Set<number>([
    dataset.meta.apogeeIndex,
    dataset.meta.maxQIndex,
    ...(dataset.meta.stageEventIndices ?? []),
    ...collectNumericExtremaIndices(rows),
    ...transitionIndices(rows, [(row) => row.phase]),
    ...nearestTimeIndices(rows, [
      ...finiteEventTimes(dataset),
      ...traceTransitionTimes(dataset),
      ...eventTimes,
    ]),
  ]);
  return selectRows(rows, [...required], maxPoints);
}

export function downsampleTraceForGncPlot(
  dataset: TelemetryDataset,
  maxPoints = GNC_PLOTLY_POINT_BUDGET,
  eventTimes: ReadonlyArray<number> = [],
): ReadonlyArray<GncTraceSample> {
  const rows = dataset.gncTrace ?? [];
  if (rows.length <= maxPoints) return rows;
  const stageTimes = (dataset.meta.stageEventIndices ?? [])
    .map((index) => dataset.samples[index]?.t)
    .filter(
      (value): value is number =>
        typeof value === "number" && Number.isFinite(value),
    );
  const required = new Set<number>([
    ...collectNumericExtremaIndices(rows),
    ...transitionIndices(rows, [
      (row) => row.flight_phase,
      (row) => row.guidance.mode,
      (row) => row.control.diagnostic_kind,
      (row) => row.sat_flag,
      (row) => row.nav.seeker_gated,
    ]),
    ...nearestTimeIndices(rows, [
      ...finiteEventTimes(dataset),
      ...traceTransitionTimes(dataset),
      ...stageTimes,
      ...eventTimes,
    ]),
  ]);
  return selectRows(rows, [...required], maxPoints);
}

/**
 * Apply the same Plotly point budget to non-telemetry reference rows such as
 * the Mission artifact's path and attitude schedules. Numeric extrema are
 * pinned so a design-reference peak cannot disappear merely because this
 * source is not represented by `TelemetryDataset`.
 */
export function downsampleReferenceRowsForGncPlot<T>(
  rows: ReadonlyArray<T>,
  maxPoints = GNC_PLOTLY_POINT_BUDGET,
): ReadonlyArray<T> {
  if (rows.length <= maxPoints) return rows;
  return selectRows(rows, collectNumericExtremaIndices(rows), maxPoints);
}
