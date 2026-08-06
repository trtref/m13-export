// SPDX-License-Identifier: Apache-2.0
//
// Pure presentation helpers for Stage 2.7. These functions do not invent a
// constraint or a trajectory value: disabled/absent/non-finite inputs remain
// explicit states for the operator-facing surface (Rule #36).

export type ConstraintMeterState =
  | "disabled"
  | "no-estimate"
  | "within-limit"
  | "near-limit"
  | "exceeded";

export interface ConstraintMeterView {
  state: ConstraintMeterState;
  observed: number | null;
  limit: number | null;
  ratio: number | null;
  barPercent: number;
  exceededBy: number | null;
  exceededPercent: number | null;
}

export interface MissionConstraintMapOverlay {
  maxRangeM: number;
  maxAltitudeM: number;
  lateralBoundM: number;
  headingDeg: number;
  corridorLengthM: number;
  noFlyZonesEnabled: boolean;
}

const NEAR_LIMIT_RATIO = 0.85;

function nonNegativeFinite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

function positiveFinite(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? value
    : 0;
}

export function buildConstraintMeter(
  observedInput: unknown,
  limitInput: unknown,
): ConstraintMeterView {
  const limit = positiveFinite(limitInput);
  if (limit === 0) {
    return {
      state: "disabled",
      observed: nonNegativeFinite(observedInput),
      limit: null,
      ratio: null,
      barPercent: 0,
      exceededBy: null,
      exceededPercent: null,
    };
  }

  const observed = nonNegativeFinite(observedInput);
  if (observed === null) {
    return {
      state: "no-estimate",
      observed: null,
      limit,
      ratio: null,
      barPercent: 0,
      exceededBy: null,
      exceededPercent: null,
    };
  }

  const ratio = observed / limit;
  const state: ConstraintMeterState =
    ratio > 1
      ? "exceeded"
      : ratio >= NEAR_LIMIT_RATIO
        ? "near-limit"
        : "within-limit";

  return {
    state,
    observed,
    limit,
    ratio,
    barPercent: Math.min(100, Math.max(0, ratio * 100)),
    exceededBy: state === "exceeded" ? observed - limit : null,
    exceededPercent: state === "exceeded" ? (ratio - 1) * 100 : null,
  };
}

export function buildMissionConstraintMapOverlay(
  constraints: Record<string, unknown> | null | undefined,
  headingDegInput: unknown,
  pathRangeMInput: unknown,
): MissionConstraintMapOverlay {
  const raw = constraints ?? {};
  const geofence =
    raw.geofence && typeof raw.geofence === "object"
      ? (raw.geofence as Record<string, unknown>)
      : {};
  const maxRangeM = positiveFinite(geofence.max_range_km) * 1000;
  const pathRangeM = positiveFinite(pathRangeMInput);
  const headingDeg =
    typeof headingDegInput === "number" && Number.isFinite(headingDegInput)
      ? ((headingDegInput % 360) + 360) % 360
      : 0;

  return {
    maxRangeM,
    maxAltitudeM: positiveFinite(geofence.max_altitude_m),
    lateralBoundM: positiveFinite(geofence.lateral_bound_km) * 1000,
    headingDeg,
    // A configured range is the authored longitudinal bound. If it is
    // disabled, the current launch-target track gives the corridor a visible
    // (and sourced) extent without inventing another operational limit.
    corridorLengthM: maxRangeM > 0 ? maxRangeM : pathRangeM,
    noFlyZonesEnabled: raw.noFlyZonesEnabled === true,
  };
}
