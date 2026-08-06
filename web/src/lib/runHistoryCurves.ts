// SPDX-License-Identifier: Apache-2.0
// web/src/lib/runHistoryCurves.ts
//
// J-GNC-SURFACE Work B — pure aggregation helpers for the run-result
// history curves the Stage-4 review did not draw. Every field is already
// on `RunResponse.history[]` → `TelemetryDataset.samples[]` (mapped by
// `mapRunResponse`); these helpers only PROJECT / integrate them into
// plot-ready series (Rule #16 consumer gap, Rule #23 shared helper).
//
// Pure (samples in → series out): the adversarial suite (Rule #57)
// drives NaN / empty / single-sample cases without mounting a chart, and
// the cumulative-impulse integrator has an exact analytic check
// (Rule #59 test-the-tester).
//
// @req Rule #16 Rule #23 Rule #36 Rule #57 Rule #59
import type { TelemetrySample } from "@/lib/mock-telemetry";

const RAD_TO_DEG = 180 / Math.PI;

export interface XySeries {
  t: number[];
  v: number[];
}

/**
 * Cumulative total impulse ∫F dt (N·s) via the trapezoidal rule over the
 * subsampled history. The final value is the delivered total impulse; the
 * curve shows the burn build-up + any coast plateaus (multi-pulse SRM).
 * `thrust` is a required field on every history sample.
 */
export function cumulativeImpulseSeries(
  samples: readonly TelemetrySample[],
): XySeries {
  const t: number[] = [];
  const v: number[] = [];
  let acc = 0;
  let prevT: number | null = null;
  let prevF = 0;
  for (const s of samples) {
    const f = Number.isFinite(s.thrust) ? s.thrust : 0;
    if (prevT !== null) {
      const dt = s.t - prevT;
      if (dt > 0) acc += 0.5 * (f + prevF) * dt;
    }
    t.push(s.t);
    v.push(acc);
    prevT = s.t;
    prevF = f;
  }
  return { t, v };
}

/** Propellant mass-flow ṁ(t) (kg/s) — only ticks that carry it. */
export function massFlowSeries(samples: readonly TelemetrySample[]): XySeries {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of samples) {
    if (typeof s.mass_flow !== "number" || !Number.isFinite(s.mass_flow))
      continue;
    t.push(s.t);
    v.push(s.mass_flow);
  }
  return { t, v };
}

/** Thrust F(t) (kN) as a run-result curve (distinct from the design-time
 *  thrust CURVE the operator authored — this is what the sim delivered). */
export function thrustSeries(samples: readonly TelemetrySample[]): XySeries {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of samples) {
    if (!Number.isFinite(s.thrust)) continue;
    t.push(s.t);
    v.push(s.thrust / 1000);
  }
  return { t, v };
}

/**
 * Q·α aeroelastic load indicator (Pa·deg): dynamic pressure × angle of
 * attack. A canonical structural-limit proxy (max Q-α gates the airframe
 * loads). `alpha` on the wire is rad; the operator-facing product uses
 * degrees (Rule #25). Only ticks carrying `alpha` contribute (Rule #36).
 */
export function qAlphaSeries(samples: readonly TelemetrySample[]): XySeries {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of samples) {
    if (typeof s.alpha !== "number" || !Number.isFinite(s.alpha)) continue;
    const val = s.q * s.alpha * RAD_TO_DEG;
    if (!Number.isFinite(val)) continue;
    t.push(s.t);
    v.push(val);
  }
  return { t, v };
}

/** Q·β side-load indicator (Pa·deg) — the yaw-plane companion to Q-α. */
export function qBetaSeries(samples: readonly TelemetrySample[]): XySeries {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of samples) {
    if (typeof s.beta !== "number" || !Number.isFinite(s.beta)) continue;
    const val = s.q * s.beta * RAD_TO_DEG;
    if (!Number.isFinite(val)) continue;
    t.push(s.t);
    v.push(val);
  }
  return { t, v };
}

export interface AtmosphereVsAltitude {
  altKm: number[];
  density: number[];
  temperature: number[];
  speedOfSound: number[];
}

/**
 * Atmosphere state as a function of altitude (km). Because density /
 * temperature / speed-of-sound are physical functions of altitude, the
 * ascent + descent legs are merged by sorting on altitude so the chart
 * shows one clean profile (Rule #36 — a real function, not a fabricated
 * monotone). Only ticks with at least one atmosphere field are kept; a
 * missing sub-field is `NaN` so Plotly gaps it (never a fake zero).
 */
export function atmosphereVsAltitude(
  samples: readonly TelemetrySample[],
): AtmosphereVsAltitude {
  const rows: {
    alt: number;
    density: number;
    temperature: number;
    sos: number;
  }[] = [];
  for (const s of samples) {
    const hasAny =
      typeof s.density === "number" ||
      typeof s.temperature === "number" ||
      typeof s.speed_of_sound === "number";
    if (!hasAny) continue;
    rows.push({
      alt: s.alt,
      density: typeof s.density === "number" ? s.density : Number.NaN,
      temperature:
        typeof s.temperature === "number" ? s.temperature : Number.NaN,
      sos: typeof s.speed_of_sound === "number" ? s.speed_of_sound : Number.NaN,
    });
  }
  rows.sort((a, b) => a.alt - b.alt);
  return {
    altKm: rows.map((r) => r.alt / 1000),
    density: rows.map((r) => r.density),
    temperature: rows.map((r) => r.temperature),
    speedOfSound: rows.map((r) => r.sos),
  };
}

export interface GroundTrack {
  lat: number[];
  lon: number[];
}

/** Ground track (lat/lon, deg) — the projected footprint. Skips
 *  non-finite fixes so a partial sample never warps the track. */
export function groundTrackSeries(
  samples: readonly TelemetrySample[],
): GroundTrack {
  const lat: number[] = [];
  const lon: number[] = [];
  for (const s of samples) {
    if (!Number.isFinite(s.lat) || !Number.isFinite(s.lon)) continue;
    lat.push(s.lat);
    lon.push(s.lon);
  }
  return { lat, lon };
}
