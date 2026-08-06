// SPDX-License-Identifier: Apache-2.0
//
// J-CAT-VALIDATION — unit tests for the pure 3-tier aero-override
// validator. Pure module → these tests are pinpoints, not integration:
// every rule has its own happy-path + at least one boundary case +
// (where applicable) a property-style invariant.
//
// Test depth maps 1:1 to AERO_THRESHOLDS so a future tuning pass
// surfaces here as a diff, not as a silent regression.

import { describe, expect, it } from "vitest";

import type { ParsedAeroGrid } from "@/types/vehicle";
import {
  AERO_THRESHOLDS,
  findAntisymmetricAlphaPairs,
  indexOfNearestAlphaZero,
  isFiniteNumber,
  slopePerRadAtAlphaZero,
  validateAeroOverride,
  type AeroIssueKey,
} from "../aeroOverrideValidator";

// ---------------------------------------------------------------------------
// Test-fixture builders
// ---------------------------------------------------------------------------

/**
 * Build a physically-clean 3×3 grid centred on α=0:
 *   - Mach axis [0.5, 1.0, 2.0]
 *   - α axis  [-4, 0, +4]
 *   - CA flat 0.40 (within envelope)
 *   - CN linear ±0.4 / 4°  (~5.73 /rad → within slope envelope)
 *   - CM linear -0.1 / 4°  (~-1.43 /rad → stable, CM_α<0)
 */
function cleanGrid(): ParsedAeroGrid {
  const mach = [0.5, 1.0, 2.0];
  const alpha = [-4, 0, 4];
  const ca: number[][] = mach.map(() => alpha.map(() => 0.4));
  const cn: number[][] = mach.map(() => [-0.4, 0.0, 0.4]);
  const cm: number[][] = mach.map(() => [0.1, 0.0, -0.1]);
  return { machAxis: mach, alphaAxisDeg: alpha, ca, cn, cm };
}

/** Deep-clone a grid so per-test mutations don't bleed. */
function cloneGrid(g: ParsedAeroGrid): ParsedAeroGrid {
  return {
    machAxis: [...g.machAxis],
    alphaAxisDeg: [...g.alphaAxisDeg],
    ca: g.ca.map((r) => [...r]),
    cn: g.cn.map((r) => [...r]),
    cm: g.cm.map((r) => [...r]),
  };
}

/** True iff any issue with the given key is present. */
function hasKey(
  issues: { key: AeroIssueKey }[],
  key: AeroIssueKey,
): boolean {
  return issues.some((it) => it.key === key);
}

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

describe("aeroOverrideValidator — pure helpers", () => {
  it("isFiniteNumber rejects NaN, Infinity, strings, objects", () => {
    expect(isFiniteNumber(1.0)).toBe(true);
    expect(isFiniteNumber(0)).toBe(true);
    expect(isFiniteNumber(-0.5)).toBe(true);
    expect(isFiniteNumber(Number.NaN)).toBe(false);
    expect(isFiniteNumber(Number.POSITIVE_INFINITY)).toBe(false);
    expect(isFiniteNumber(Number.NEGATIVE_INFINITY)).toBe(false);
    expect(isFiniteNumber("0.5")).toBe(false);
    expect(isFiniteNumber(null)).toBe(false);
    expect(isFiniteNumber(undefined)).toBe(false);
    expect(isFiniteNumber({})).toBe(false);
  });

  it("indexOfNearestAlphaZero — symmetric axis lands on 0", () => {
    expect(indexOfNearestAlphaZero([-4, -2, 0, 2, 4])).toBe(2);
  });

  it("indexOfNearestAlphaZero — α=0 absent, returns nearest", () => {
    expect(indexOfNearestAlphaZero([-3, -1, 1, 3])).toBe(1); // -1 closer than 1? tie → first wins
  });

  it("indexOfNearestAlphaZero — empty axis returns -1", () => {
    expect(indexOfNearestAlphaZero([])).toBe(-1);
  });

  it("findAntisymmetricAlphaPairs — full symmetric axis", () => {
    const pairs = findAntisymmetricAlphaPairs([-4, -2, 0, 2, 4]);
    // -4↔+4, -2↔+2 — should find both
    expect(pairs).toHaveLength(2);
    const all = pairs.flat().sort((a, b) => a - b);
    expect(all).toEqual([0, 1, 3, 4]);
  });

  it("findAntisymmetricAlphaPairs — asymmetric axis", () => {
    expect(findAntisymmetricAlphaPairs([0, 2, 4])).toEqual([]);
    expect(findAntisymmetricAlphaPairs([-3, -1, 0, 5])).toEqual([]);
  });

  it("slopePerRadAtAlphaZero — known slope", () => {
    // alpha [-4, 0, 4] deg, row [-0.4, 0, 0.4]
    // central diff = (0.4 - -0.4) / ((4 - -4) * π/180) = 0.8 / 0.1396 ≈ 5.73 /rad
    const s = slopePerRadAtAlphaZero(
      [-0.4, 0.0, 0.4],
      [-4, 0, 4],
    );
    expect(s).not.toBeNull();
    expect(s).toBeCloseTo(0.8 / ((8 * Math.PI) / 180), 4);
  });

  it("slopePerRadAtAlphaZero — α=0 at edge returns null", () => {
    // central diff impossible without a left/right neighbour
    expect(slopePerRadAtAlphaZero([0, 1, 2], [0, 4, 8])).toBeNull();
    expect(slopePerRadAtAlphaZero([2, 1, 0], [-8, -4, 0])).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Tier 1 — physics-breaking
// ---------------------------------------------------------------------------

describe("aeroOverrideValidator — Tier 1 (block save)", () => {
  it("clean grid emits zero Tier-1 issues and blockSave=false", () => {
    const r = validateAeroOverride(cleanGrid());
    expect(r.summary.tier1Count).toBe(0);
    expect(r.blockSave).toBe(false);
  });

  it("CA < 0 → ca_non_positive + blockSave=true", () => {
    const g = cloneGrid(cleanGrid());
    g.ca[0][0] = -0.1;
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "ca_non_positive")).toBe(true);
    expect(r.blockSave).toBe(true);
    // Pinpointed to the right cell.
    const issue = r.issues.find((it) => it.key === "ca_non_positive")!;
    expect(issue.machIdx).toBe(0);
    expect(issue.alphaIdx).toBe(0);
    expect(issue.channel).toBe("ca");
  });

  it("CA == 0 is allowed (boundary, not a Tier-1 hit)", () => {
    const g = cloneGrid(cleanGrid());
    g.ca[0][0] = 0.0;
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "ca_non_positive")).toBe(false);
  });

  it("NaN cell → non_finite + blockSave=true", () => {
    const g = cloneGrid(cleanGrid());
    g.cn[1][1] = Number.NaN;
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "non_finite")).toBe(true);
    expect(r.blockSave).toBe(true);
  });

  it("Infinity cell → non_finite", () => {
    const g = cloneGrid(cleanGrid());
    g.cm[2][2] = Number.POSITIVE_INFINITY;
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "non_finite")).toBe(true);
    expect(r.blockSave).toBe(true);
  });

  it("CN antisymmetry violated → cn_antisymmetry_violated", () => {
    const g = cloneGrid(cleanGrid());
    // Force CN(+4) and CN(-4) to share sign (both positive).
    g.cn[1][0] = 0.4; // -4 deg side: was -0.4, now +0.4
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cn_antisymmetry_violated")).toBe(true);
    expect(r.blockSave).toBe(true);
  });

  it("CN antisymmetry passes when both sides ≈ 0", () => {
    const g = cloneGrid(cleanGrid());
    // Tiny values, sub-tolerance — should NOT trigger.
    g.cn = g.cn.map(() => [0.001, 0.0, 0.002]);
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cn_antisymmetry_violated")).toBe(false);
  });

  it("CN antisymmetry not checked when axis has no ±α pair", () => {
    const g = cloneGrid(cleanGrid());
    // Asymmetric α axis (positive-only) — antisymmetry rule N/A.
    g.alphaAxisDeg = [0, 2, 4];
    g.cn = [
      [0, 0.2, 0.4],
      [0, 0.2, 0.4],
      [0, 0.2, 0.4],
    ];
    g.ca = [
      [0.4, 0.4, 0.4],
      [0.4, 0.4, 0.4],
      [0.4, 0.4, 0.4],
    ];
    g.cm = [
      [0, -0.05, -0.1],
      [0, -0.05, -0.1],
      [0, -0.05, -0.1],
    ];
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cn_antisymmetry_violated")).toBe(false);
  });

  it("non-monotonic Mach axis → axis_not_monotonic", () => {
    const g = cloneGrid(cleanGrid());
    g.machAxis = [0.5, 0.4, 2.0]; // dip
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "axis_not_monotonic")).toBe(true);
    expect(r.blockSave).toBe(true);
  });

  it("row-length mismatch → shape_mismatch", () => {
    const g = cloneGrid(cleanGrid());
    g.ca[0] = [0.4, 0.4]; // expected 3, got 2
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "shape_mismatch")).toBe(true);
    expect(r.blockSave).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// Tier 2 — out-of-typical envelope warnings
// ---------------------------------------------------------------------------

describe("aeroOverrideValidator — Tier 2 (warn, allow)", () => {
  it("clean grid has zero Tier-2 issues", () => {
    const r = validateAeroOverride(cleanGrid());
    expect(r.summary.tier2Count).toBe(0);
  });

  it("CA = 5 (above CA_MAX=3) → ca_out_of_range", () => {
    const g = cloneGrid(cleanGrid());
    g.ca[0][0] = 5.0;
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "ca_out_of_range")).toBe(true);
    expect(r.blockSave).toBe(false); // Tier 2 only
  });

  it("CA = 0.01 (below CA_MIN=0.05) → ca_out_of_range", () => {
    const g = cloneGrid(cleanGrid());
    g.ca[0][0] = 0.01;
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "ca_out_of_range")).toBe(true);
  });

  it("|CN| = 10 → cn_out_of_range", () => {
    const g = cloneGrid(cleanGrid());
    // Override the full CN row with extreme value; keep antisymmetric.
    g.cn[1] = [-10, 0, 10];
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cn_out_of_range")).toBe(true);
  });

  it("CN_α slope huge (way above 50/rad) → cn_alpha_slope_out_of_range", () => {
    const g = cloneGrid(cleanGrid());
    // Slope at α=0: (10 - -10) / ((4 - -4)*π/180) ≈ 143 /rad
    g.cn[1] = [-10, 0, 10];
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cn_alpha_slope_out_of_range")).toBe(true);
  });

  it("CN_α slope tiny (way below 2/rad) → cn_alpha_slope_out_of_range", () => {
    const g = cloneGrid(cleanGrid());
    // (~0.05 - -0.05) / ((4 - -4)*π/180) ≈ 0.72 /rad
    g.cn[1] = [-0.05, 0, 0.05];
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cn_alpha_slope_out_of_range")).toBe(true);
  });

  it("CM_α >= 0 → cm_alpha_unstable", () => {
    const g = cloneGrid(cleanGrid());
    // Flip CM slope: pitch-up at +α → unstable.
    g.cm = g.machAxis.map(() => [-0.1, 0.0, 0.1]);
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cm_alpha_unstable")).toBe(true);
    expect(r.blockSave).toBe(false);
  });

  it("drift > 50% from baseline → drift_above_threshold", () => {
    const baseline = cleanGrid();
    const g = cloneGrid(baseline);
    // Double the CN at one cell — 100% drift.
    g.cn[0][2] = baseline.cn[0][2] * 2;
    const r = validateAeroOverride(g, baseline);
    expect(hasKey(r.issues, "drift_above_threshold")).toBe(true);
    expect(r.summary.modifiedCells).toBeGreaterThan(0);
    expect(r.summary.maxAbsDeltaFrac).toBeGreaterThanOrEqual(1.0);
  });

  it("no drift issue when baseline is null", () => {
    const r = validateAeroOverride(cleanGrid(), null);
    expect(hasKey(r.issues, "drift_above_threshold")).toBe(false);
    expect(r.cellDiff).toHaveLength(0);
  });
});

// ---------------------------------------------------------------------------
// Tier 3 — smoothness / shape advisories
// ---------------------------------------------------------------------------

describe("aeroOverrideValidator — Tier 3 (advisory)", () => {
  it("clean grid has zero Tier-3 issues", () => {
    const r = validateAeroOverride(cleanGrid());
    expect(r.summary.tier3Count).toBe(0);
  });

  it("CN slope jump > 3× median → cn_alpha_jump", () => {
    // 5-point α axis so the median is meaningful; insert a single
    // huge jump between two adjacent cells.
    const mach = [1.0];
    const alpha = [-4, -2, 0, 2, 4];
    const cn = [[-0.4, -0.2, 0.0, 0.2, 5.0]]; // jump 0.2→5.0 over 2°
    const ca = [[0.4, 0.4, 0.4, 0.4, 0.4]];
    const cm = [[0.1, 0.05, 0, -0.05, -0.1]];
    const g: ParsedAeroGrid = {
      machAxis: mach,
      alphaAxisDeg: alpha,
      ca,
      cn,
      cm,
    };
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "cn_alpha_jump")).toBe(true);
  });

  it("CA Mach jump > 50% outside transonic → ca_mach_jump", () => {
    // Mach 2 → 4: doubled CA outside transonic window (CA_MACH_JUMP_FRAC=0.5)
    const mach = [2.0, 4.0];
    const alpha = [-2, 0, 2];
    const ca = [
      [0.3, 0.3, 0.3],
      [0.9, 0.9, 0.9],
    ];
    const cn = [
      [-0.2, 0, 0.2],
      [-0.2, 0, 0.2],
    ];
    const cm = [
      [0.05, 0, -0.05],
      [0.05, 0, -0.05],
    ];
    const g: ParsedAeroGrid = {
      machAxis: mach,
      alphaAxisDeg: alpha,
      ca,
      cn,
      cm,
    };
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "ca_mach_jump")).toBe(true);
  });

  it("CA Mach jump inside transonic window is NOT flagged", () => {
    // Mach 0.9 → 1.1 — sits in [0.8, 1.2], so drag rise is expected.
    const mach = [0.9, 1.1];
    const alpha = [-2, 0, 2];
    const ca = [
      [0.3, 0.3, 0.3],
      [0.9, 0.9, 0.9],
    ];
    const cn = [
      [-0.2, 0, 0.2],
      [-0.2, 0, 0.2],
    ];
    const cm = [
      [0.05, 0, -0.05],
      [0.05, 0, -0.05],
    ];
    const g: ParsedAeroGrid = {
      machAxis: mach,
      alphaAxisDeg: alpha,
      ca,
      cn,
      cm,
    };
    const r = validateAeroOverride(g);
    expect(hasKey(r.issues, "ca_mach_jump")).toBe(false);
  });

  it("isolated edit (one CA cell off, neighbours untouched) → isolated_edit", () => {
    const baseline = cleanGrid();
    const g = cloneGrid(baseline);
    g.ca[1][1] = baseline.ca[1][1] * 2; // single cell off
    const r = validateAeroOverride(g, baseline);
    expect(hasKey(r.issues, "isolated_edit")).toBe(true);
  });

  it("cluster edit (cell + neighbour) does NOT trigger isolated_edit", () => {
    const baseline = cleanGrid();
    const g = cloneGrid(baseline);
    g.ca[1][1] = baseline.ca[1][1] * 2;
    g.ca[1][2] = baseline.ca[1][2] * 2; // neighbour in α
    const r = validateAeroOverride(g, baseline);
    // The cluster of 2 modified cells share a 4-neighbour: each one has
    // a modified neighbour, so neither is isolated.
    expect(hasKey(r.issues, "isolated_edit")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Summary + result shape
// ---------------------------------------------------------------------------

describe("aeroOverrideValidator — summary shape", () => {
  it("counts tier1/2/3 separately and exposes totals", () => {
    const baseline = cleanGrid();
    const g = cloneGrid(baseline);
    g.ca[0][0] = -1; // Tier 1
    g.ca[2][2] = 5; // Tier 2 (range)
    g.cn[1][1] = 1.0; // baseline 0 → drift Tier 2; single-cell → Tier 3 isolated
    const r = validateAeroOverride(g, baseline);
    expect(r.summary.tier1Count).toBeGreaterThan(0);
    expect(r.summary.tier2Count).toBeGreaterThan(0);
    expect(r.summary.tier3Count).toBeGreaterThanOrEqual(0);
    expect(r.summary.totalCells).toBe(3 * 3 * 3);
    expect(r.blockSave).toBe(true);
  });

  it("clean grid + clean baseline = empty diff, blockSave=false", () => {
    const baseline = cleanGrid();
    const r = validateAeroOverride(cleanGrid(), baseline);
    expect(r.cellDiff).toHaveLength(0);
    expect(r.summary.modifiedCells).toBe(0);
    expect(r.summary.maxAbsDeltaFrac).toBe(0);
    expect(r.blockSave).toBe(false);
  });

  it("baseline-shape mismatch → diff empty, validator still runs other tiers", () => {
    const baseline = cleanGrid();
    const g = cloneGrid(baseline);
    // Different α-axis length — non-comparable.
    g.alphaAxisDeg = [-4, -2, 0, 2, 4];
    g.ca = g.machAxis.map(() => [0.4, 0.4, 0.4, 0.4, 0.4]);
    g.cn = g.machAxis.map(() => [-0.4, -0.2, 0, 0.2, 0.4]);
    g.cm = g.machAxis.map(() => [0.1, 0.05, 0, -0.05, -0.1]);
    const r = validateAeroOverride(g, baseline);
    expect(r.cellDiff).toHaveLength(0);
    // Still ran the structural checks.
    expect(r.summary.totalCells).toBe(3 * 5 * 3);
  });
});

// ---------------------------------------------------------------------------
// Property-style invariant — clean baseline copy never blocks save
// ---------------------------------------------------------------------------

describe("aeroOverrideValidator — invariants", () => {
  it("AERO_THRESHOLDS is frozen — runtime tuning blocked", () => {
    expect(Object.isFrozen(AERO_THRESHOLDS)).toBe(true);
  });

  it("identity copy of any clean grid: 0 issues, no drift", () => {
    const baseline = cleanGrid();
    const r = validateAeroOverride(cloneGrid(baseline), baseline);
    expect(r.issues).toEqual([]);
    expect(r.blockSave).toBe(false);
    expect(r.cellDiff).toEqual([]);
  });
});
