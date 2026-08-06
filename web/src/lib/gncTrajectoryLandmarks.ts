// SPDX-License-Identifier: Apache-2.0
/**
 * Flight landmarks and end-of-series reasons for the range/altitude chart.
 *
 * The trajectory chart plotted two bare polylines: no apogee, no max-Q, no
 * stage event, and — worst — no statement of WHY a series stops. The no-control
 * baseline ends far short of the guided run because a naked airframe lands
 * early, but with nothing drawn at its last point that reads as truncated data
 * rather than as the comparison it is.
 *
 * Everything here comes from PUBLISHED backend truth: `apogeeIndex`,
 * `maxQIndex`, `stageEventIndices`, `impactEvent`. Nothing is inferred — in
 * particular a stage event is never re-labelled "burnout" or "separation",
 * because the backend publishes indices without subtypes and guessing one would
 * assert a physical claim the run never made (Rule #36, Rule #102).
 *
 * @req Rule #23 Rule #36 Rule #51 Rule #57 Rule #102 Rule #114
 */
import type { TelemetryDataset } from "@/lib/mock-telemetry";

export type TrajectoryLandmarkKind = "apogee" | "max-q" | "stage-event";

/** Why a plotted series stops where it stops. */
export type SeriesEndKind =
  | "ground_impact"
  | "target_intercept"
  | "failed"
  | "horizon"
  | "unpublished";

export interface TrajectoryLandmark {
  readonly kind: TrajectoryLandmarkKind;
  readonly timeS: number;
  readonly rangeKm: number;
  readonly altKm: number;
  /** Published magnitude for the landmark (apogee m, max-Q kPa); null for stage events. */
  readonly value: number | null;
  readonly unit: string | null;
  readonly decimals: number;
  /** Distinguishes repeated stage events; 0 for singletons. */
  readonly sequence: number;
}

export interface SeriesEndNote {
  readonly kind: SeriesEndKind;
  readonly timeS: number;
  readonly rangeKm: number;
  readonly altKm: number;
  /** Backend-published free text (`impactEvent.reason`), when there is one. */
  readonly reason: string | null;
}

interface Point {
  readonly rangeKm: number;
  readonly altKm: number;
  readonly timeS: number;
}

/**
 * Ground-track range + altitude of one sample, in km. Mirrors `trajectoryXY`
 * in the panel: `hypot(north, east)`. Returns null when the sample lacks a
 * complete finite spatial position — never a silent (0,0) (Rule #13).
 */
function pointAt(dataset: TelemetryDataset, index: number): Point | null {
  const sample = dataset.samples[index];
  if (!sample) return null;
  const northM = sample.north_m;
  const eastM = sample.east_m;
  if (
    !Number.isFinite(sample.t) ||
    !Number.isFinite(sample.alt) ||
    !Number.isFinite(northM) ||
    !Number.isFinite(eastM)
  ) {
    return null;
  }
  return {
    rangeKm: Math.hypot(northM as number, eastM as number) / 1000,
    altKm: sample.alt / 1000,
    timeS: sample.t,
  };
}

function validIndex(dataset: TelemetryDataset, value: unknown): number | null {
  if (!Number.isInteger(value)) return null;
  const index = value as number;
  return index >= 0 && index < dataset.samples.length ? index : null;
}

/**
 * Landmarks in flight order.
 *
 * Suppressed entirely when the run is flagged unreliable: `apogee_m` and
 * `max_q_pa` are fabricated numerics in that case, and drawing a labelled peak
 * from them would launder a rejected result into the chart (Rule #36).
 */
export function deriveTrajectoryLandmarks(
  dataset: TelemetryDataset | null | undefined,
): TrajectoryLandmark[] {
  if (!dataset || dataset.samples.length === 0) return [];
  if (dataset.meta.reliable === false) return [];
  const landmarks: TrajectoryLandmark[] = [];

  const apogeeIndex = validIndex(dataset, dataset.meta.apogeeIndex);
  const apogeePoint =
    apogeeIndex === null ? null : pointAt(dataset, apogeeIndex);
  if (apogeePoint && Number.isFinite(dataset.meta.apogee_m)) {
    landmarks.push({
      kind: "apogee",
      timeS: apogeePoint.timeS,
      rangeKm: apogeePoint.rangeKm,
      altKm: apogeePoint.altKm,
      // The published peak, NOT the plotted sample's altitude: the sampled
      // history can land one tick off the true peak (Rule #51 D1-A).
      value: dataset.meta.apogee_m,
      unit: "m",
      decimals: 0,
      sequence: 0,
    });
  }

  const maxQIndex = validIndex(dataset, dataset.meta.maxQIndex);
  const maxQPoint = maxQIndex === null ? null : pointAt(dataset, maxQIndex);
  if (maxQPoint && Number.isFinite(dataset.meta.max_q_pa)) {
    landmarks.push({
      kind: "max-q",
      timeS: maxQPoint.timeS,
      rangeKm: maxQPoint.rangeKm,
      altKm: maxQPoint.altKm,
      value: dataset.meta.max_q_pa / 1000,
      unit: "kPa",
      decimals: 1,
      sequence: 0,
    });
  }

  const stageIndices = Array.from(
    new Set(
      (dataset.meta.stageEventIndices ?? []).filter(
        (index) => validIndex(dataset, index) !== null,
      ),
    ),
  ).sort((left, right) => left - right);
  stageIndices.forEach((index, sequence) => {
    const point = pointAt(dataset, index);
    if (!point) return;
    landmarks.push({
      kind: "stage-event",
      timeS: point.timeS,
      rangeKm: point.rangeKm,
      altKm: point.altKm,
      value: null,
      unit: null,
      decimals: 0,
      sequence,
    });
  });

  return landmarks.sort((left, right) => left.timeS - right.timeS);
}

/**
 * Where and why a series stops.
 *
 * `impactEvent` is the honest end-of-run record; when it is absent the note
 * still renders at the last plotted sample with kind `"unpublished"` so the
 * operator is told the run's end reason was not published, rather than being
 * left to read a bare line-end as a data dropout (Rule #13, Rule #88).
 */
export function deriveSeriesEndNote(
  dataset: TelemetryDataset | null | undefined,
): SeriesEndNote | null {
  if (!dataset || dataset.samples.length === 0) return null;
  const lastPoint = pointAt(dataset, dataset.samples.length - 1);
  if (!lastPoint) return null;
  const impact = dataset.meta.impactEvent;
  const kind: SeriesEndKind =
    impact?.kind === "ground_impact" ||
    impact?.kind === "target_intercept" ||
    impact?.kind === "failed" ||
    impact?.kind === "horizon"
      ? impact.kind
      : "unpublished";
  return {
    kind,
    // The plotted end, not `impactEvent.t_s`: the marker must sit on the drawn
    // polyline. The published instant is carried in the hover text instead, so
    // a sub-step interpolated impact is not silently redrawn at a sample.
    timeS: lastPoint.timeS,
    rangeKm: lastPoint.rangeKm,
    altKm: lastPoint.altKm,
    reason: impact?.reason ?? null,
  };
}
