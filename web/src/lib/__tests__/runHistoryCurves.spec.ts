// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/runHistoryCurves.spec.ts
//
// J-GNC-SURFACE Work B — adversarial + analytic unit tests for the pure
// history-curve aggregations (Rule #57 + Rule #59).
import { describe, expect, it } from "vitest";

import {
  atmosphereVsAltitude,
  cumulativeImpulseSeries,
  groundTrackSeries,
  massFlowSeries,
  qAlphaSeries,
  qBetaSeries,
  thrustSeries,
} from "@/lib/runHistoryCurves";
import type { TelemetrySample } from "@/lib/mock-telemetry";

function sample(p: Partial<TelemetrySample> & { t: number }): TelemetrySample {
  return {
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "boost",
    ...p,
  };
}

describe("cumulativeImpulseSeries", () => {
  it("integrates constant thrust exactly (analytic check)", () => {
    // 1000 N held over t = 0..3 s ⇒ ∫ = 3000 N·s (trapezoid is exact
    // for a constant integrand).
    const s = cumulativeImpulseSeries([
      sample({ t: 0, thrust: 1000 }),
      sample({ t: 1, thrust: 1000 }),
      sample({ t: 2, thrust: 1000 }),
      sample({ t: 3, thrust: 1000 }),
    ]);
    expect(s.v[0]).toBe(0);
    expect(s.v[3]).toBeCloseTo(3000, 6);
  });

  it("handles a coast plateau (multi-pulse) monotonically", () => {
    const s = cumulativeImpulseSeries([
      sample({ t: 0, thrust: 2000 }),
      sample({ t: 1, thrust: 2000 }),
      sample({ t: 2, thrust: 0 }), // coast
      sample({ t: 3, thrust: 0 }),
    ]);
    // ramp 0→2000 over [0,1] adds 1000; [1,2] with 2000→0 adds 1000; then flat.
    expect(s.v[1]).toBeCloseTo(2000, 6);
    expect(s.v[2]).toBeCloseTo(3000, 6);
    expect(s.v[3]).toBeCloseTo(3000, 6);
  });

  it("returns empty for empty input", () => {
    expect(cumulativeImpulseSeries([])).toEqual({ t: [], v: [] });
  });
});

describe("qAlphaSeries / qBetaSeries", () => {
  it("computes q·α in Pa·deg only where alpha is present", () => {
    const s = qAlphaSeries([
      sample({ t: 0, q: 1000, alpha: Math.PI / 180 }), // 1° ⇒ 1000 Pa·deg
      sample({ t: 1, q: 2000 }), // no alpha ⇒ skipped
      sample({ t: 2, q: 500, alpha: (2 * Math.PI) / 180 }), // 2° ⇒ 1000
    ]);
    expect(s.t).toEqual([0, 2]);
    expect(s.v[0]).toBeCloseTo(1000, 6);
    expect(s.v[1]).toBeCloseTo(1000, 6);
  });

  it("qBeta skips non-finite", () => {
    const s = qBetaSeries([
      sample({ t: 0, q: 1000, beta: NaN }),
      sample({ t: 1, q: 1000, beta: Math.PI / 180 }),
    ]);
    expect(s.t).toEqual([1]);
  });
});

describe("massFlowSeries / thrustSeries", () => {
  it("massFlow skips ticks without the field", () => {
    const s = massFlowSeries([
      sample({ t: 0 }),
      sample({ t: 1, mass_flow: 2.5 }),
    ]);
    expect(s.t).toEqual([1]);
    expect(s.v).toEqual([2.5]);
  });
  it("thrust is reported in kN", () => {
    const s = thrustSeries([sample({ t: 0, thrust: 50000 })]);
    expect(s.v[0]).toBeCloseTo(50, 6);
  });
});

describe("atmosphereVsAltitude", () => {
  it("sorts by altitude and gaps missing sub-fields with NaN", () => {
    const a = atmosphereVsAltitude([
      sample({ t: 2, alt: 3000, density: 0.9, temperature: 270 }), // no sos
      sample({ t: 0, alt: 0, density: 1.225, temperature: 288, speed_of_sound: 340 }),
      sample({ t: 5, alt: 1000 }), // no atmosphere fields ⇒ dropped
    ]);
    expect(a.altKm).toEqual([0, 3]); // sorted, third row dropped
    expect(a.density[0]).toBeCloseTo(1.225, 6);
    expect(Number.isNaN(a.speedOfSound[1])).toBe(true); // 3 km row lacked sos
  });
});

describe("groundTrackSeries", () => {
  it("keeps only finite fixes", () => {
    const g = groundTrackSeries([
      sample({ t: 0, lat: 30.1, lon: 31.2 }),
      sample({ t: 1, lat: NaN, lon: 31.3 }),
      sample({ t: 2, lat: 30.3, lon: 31.4 }),
    ]);
    expect(g.lat).toEqual([30.1, 30.3]);
    expect(g.lon).toEqual([31.2, 31.4]);
  });
});
