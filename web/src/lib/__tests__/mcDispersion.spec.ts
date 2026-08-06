// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/mcDispersion.spec.ts
//
// J-REPORT-DISP Work A — adversarial unit tests for the pure Monte-Carlo
// dispersion statistics + confidence-ellipse geometry (Rule #57 + #59).
import { describe, expect, it } from "vitest";

import {
  centroid,
  confidenceEllipse,
  describe as describeStats,
  finiteNumbers,
  histogram,
  impactPoints,
} from "@/lib/mcDispersion";

describe("finiteNumbers", () => {
  it("keeps only finite numbers, drops null/undefined/NaN/Inf", () => {
    expect(
      finiteNumbers([1, null, 2, undefined, NaN, Infinity, -Infinity, 3.5]),
    ).toEqual([1, 2, 3.5]);
  });

  it("returns empty for empty input", () => {
    expect(finiteNumbers([])).toEqual([]);
  });
});

describe("describe (SampleStats)", () => {
  it("computes mean / sample-std(ddof=1) / SEM / quartiles / min / max", () => {
    // 2,4,4,4,5,5,7,9 — the textbook std=2 dataset (population std=2,
    // sample std ddof=1 = √(32/7) ≈ 2.138).
    const s = describeStats([2, 4, 4, 4, 5, 5, 7, 9]);
    expect(s.n).toBe(8);
    expect(s.mean).toBeCloseTo(5, 10);
    expect(s.std).toBeCloseTo(Math.sqrt(32 / 7), 10);
    expect(s.sem).toBeCloseTo(Math.sqrt(32 / 7) / Math.sqrt(8), 10);
    expect(s.min).toBe(2);
    expect(s.max).toBe(9);
    expect(s.median).toBeCloseTo(4.5, 10);
  });

  it("filters non-finite before computing (Rule #36 — no NaN in the mean)", () => {
    const s = describeStats([10, NaN, 20, null, 30, Infinity]);
    expect(s.n).toBe(3);
    expect(s.mean).toBeCloseTo(20, 10);
  });

  it("returns all-null for an empty sample (Rule #36 — never a fabricated 0)", () => {
    const s = describeStats([]);
    expect(s).toEqual({
      n: 0,
      mean: null,
      std: null,
      sem: null,
      min: null,
      q25: null,
      median: null,
      q75: null,
      max: null,
    });
  });

  it("returns null std/SEM for a single sample (need n>=2 for ddof=1)", () => {
    const s = describeStats([42]);
    expect(s.n).toBe(1);
    expect(s.mean).toBe(42);
    expect(s.median).toBe(42);
    expect(s.min).toBe(42);
    expect(s.max).toBe(42);
    expect(s.std).toBeNull();
    expect(s.sem).toBeNull();
  });

  it("linear-interpolates quartiles (type-7 / numpy default)", () => {
    // 1..5 → q25 = 2, median = 3, q75 = 4 exactly.
    const s = describeStats([1, 2, 3, 4, 5]);
    expect(s.q25).toBeCloseTo(2, 10);
    expect(s.median).toBeCloseTo(3, 10);
    expect(s.q75).toBeCloseTo(4, 10);
  });
});

describe("impactPoints", () => {
  it("swaps wire [north, east] → {east, north} and drops null/malformed", () => {
    const pts = impactPoints([
      [3, 4], // north=3, east=4
      null, // open-loop trial ⇒ dropped
      [NaN, 5], // non-finite north ⇒ dropped
      [6, Infinity], // non-finite east ⇒ dropped
      [7], // wrong arity ⇒ dropped
      [1, 2],
    ]);
    expect(pts).toEqual([
      { east: 4, north: 3 },
      { east: 2, north: 1 },
    ]);
  });

  it("returns empty for empty input", () => {
    expect(impactPoints([])).toEqual([]);
  });
});

describe("centroid", () => {
  it("averages east + north", () => {
    const c = centroid([
      { east: 0, north: 0 },
      { east: 2, north: 4 },
      { east: 4, north: 8 },
    ]);
    expect(c).not.toBeNull();
    expect(c!.east).toBeCloseTo(2, 10);
    expect(c!.north).toBeCloseTo(4, 10);
  });

  it("returns null for no points (Rule #36)", () => {
    expect(centroid([])).toBeNull();
  });
});

describe("confidenceEllipse", () => {
  it("returns a closed polyline for a well-formed 2-D cloud", () => {
    // Isotropic-ish cloud around (10, 20).
    const pts = [
      { east: 9, north: 19 },
      { east: 11, north: 21 },
      { east: 9, north: 21 },
      { east: 11, north: 19 },
      { east: 10, north: 20 },
      { east: 8, north: 20 },
      { east: 12, north: 20 },
    ];
    const e = confidenceEllipse(pts, 0.5, 64);
    expect(e).not.toBeNull();
    // Closed loop: first == last (segments+1 points).
    expect(e!.east).toHaveLength(65);
    expect(e!.east[0]).toBeCloseTo(e!.east[64]!, 10);
    expect(e!.north[0]).toBeCloseTo(e!.north[64]!, 10);
    // Centred on the centroid (mean east≈10, north≈20): the polyline
    // mean should be ≈ the centroid.
    const meanEast = e!.east.reduce((a, b) => a + b, 0) / e!.east.length;
    const meanNorth = e!.north.reduce((a, b) => a + b, 0) / e!.north.length;
    expect(meanEast).toBeCloseTo(10, 0);
    expect(meanNorth).toBeCloseTo(20, 0);
  });

  it("scales with containment (95% ellipse bigger than 50%)", () => {
    const pts = [
      { east: 9, north: 19 },
      { east: 11, north: 21 },
      { east: 9, north: 21 },
      { east: 11, north: 19 },
      { east: 10, north: 20 },
    ];
    const e50 = confidenceEllipse(pts, 0.5, 64)!;
    const e95 = confidenceEllipse(pts, 0.95, 64)!;
    // Compare the max east-extent from centroid — 95% must be wider.
    const extent = (arr: number[]) =>
      Math.max(...arr) - Math.min(...arr);
    expect(extent(e95.east)).toBeGreaterThan(extent(e50.east));
  });

  it("returns null for fewer than 3 points (Rule #36 no ellipse)", () => {
    expect(
      confidenceEllipse([
        { east: 0, north: 0 },
        { east: 1, north: 1 },
      ]),
    ).toBeNull();
  });

  it("returns null for collinear impacts (degenerate covariance)", () => {
    // All on a line ⇒ minor eigenvalue 0 ⇒ no 2-D ellipse.
    const pts = [
      { east: 0, north: 0 },
      { east: 1, north: 1 },
      { east: 2, north: 2 },
      { east: 3, north: 3 },
    ];
    expect(confidenceEllipse(pts)).toBeNull();
  });

  it("rejects out-of-range containment", () => {
    const pts = [
      { east: 0, north: 0 },
      { east: 1, north: 1 },
      { east: 0, north: 1 },
    ];
    expect(confidenceEllipse(pts, 0)).toBeNull();
    expect(confidenceEllipse(pts, 1)).toBeNull();
    expect(confidenceEllipse(pts, 1.5)).toBeNull();
  });
});

describe("histogram", () => {
  it("bins a spread sample into √n bins by default", () => {
    const h = histogram([1, 2, 3, 4, 5, 6, 7, 8, 9]); // n=9 ⇒ 3 bins
    expect(h.counts).toHaveLength(3);
    expect(h.centers).toHaveLength(3);
    expect(h.binWidth).toBeCloseTo((9 - 1) / 3, 10);
    // Total count preserved.
    expect(h.counts.reduce((a, b) => a + b, 0)).toBe(9);
  });

  it("honors an explicit bin count", () => {
    const h = histogram([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 5);
    expect(h.counts).toHaveLength(5);
    expect(h.counts.reduce((a, b) => a + b, 0)).toBe(11);
  });

  it("puts the max value in the last bin (no off-by-one overflow)", () => {
    const h = histogram([0, 10], 2);
    expect(h.counts).toEqual([1, 1]);
  });

  it("returns a single degenerate bin with null width for all-identical (Rule #36)", () => {
    const h = histogram([5, 5, 5, 5]);
    expect(h.counts).toEqual([4]);
    expect(h.centers).toEqual([5]);
    expect(h.binWidth).toBeNull();
  });

  it("returns empty + null width for an empty / all-non-finite sample", () => {
    expect(histogram([])).toEqual({ centers: [], counts: [], binWidth: null });
    expect(histogram([NaN, null, Infinity])).toEqual({
      centers: [],
      counts: [],
      binWidth: null,
    });
  });
});
